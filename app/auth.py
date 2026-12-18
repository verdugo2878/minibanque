"""MiniBanque : authentification des agents en deux étapes.

Étape 1 : identifiant + mot de passe (haché avec scrypt, jamais stocké en clair).
Étape 2 : un second facteur, au choix :
  - Face ID, Touch ID, empreinte ou Windows Hello, par une clé d'accès (passkey, norme WebAuthn) ;
  - code à 6 chiffres d'une application d'authentification (TOTP : Google Authenticator,
    Microsoft Authenticator, Authy...). Obligatoire à la première connexion : c'est le
    facteur de secours qui marche partout.

Tout l'état partagé est en base (comptes, verrouillage, clés) ou dans le cookie de session
signé par SECRET_KEY : n'importe quel pod peut servir n'importe quelle étape.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from functools import lru_cache
from urllib.parse import urlsplit

import click
import pymysql
import pyotp
import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet, InvalidToken
from flask import (Blueprint, current_app, flash, g, jsonify, redirect, render_template, request,
                   session, url_for)
from markupsafe import Markup
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)
from werkzeug.security import check_password_hash, generate_password_hash

import db

bp = Blueprint("auth", __name__, cli_group=None)   # commandes : flask --app app creer-agent ...

# ---------- Réglages (variables d'environnement, valeurs par défaut raisonnables) ----------

ESSAIS_MAX = int(os.environ.get("AUTH_ESSAIS_MAX", "5"))            # échecs avant verrouillage
VERROU_MINUTES = int(os.environ.get("AUTH_VERROU_MINUTES", "15"))   # durée du verrouillage
INACTIVITE_MINUTES = int(os.environ.get("SESSION_INACTIVITE_MINUTES", "15"))
ETAPE2_SECONDES = 300            # délai pour terminer l'étape 2 après le mot de passe
MDP_LONGUEUR_MIN = 12
EMETTEUR_TOTP = "MiniBanque"

# Pages accessibles sans être connecté.
PUBLIQUES = {"health", "ready", "static", "auth.connexion", "auth.verification", "auth.verifier_code",
             "auth.cle_connexion_options", "auth.cle_connexion_verifier", "auth.configuration",
             "auth.annuler"}

# Hachage factice : même temps de réponse que l'identifiant existe ou non.
_HACHE_FACTICE = generate_password_hash("mot-de-passe-factice-pour-le-temps-constant")


# ---------- Schéma (créé aussi par l'application si la base existait déjà) ----------

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS utilisateurs (
      id                  INT AUTO_INCREMENT PRIMARY KEY,
      identifiant         VARCHAR(50)  NOT NULL UNIQUE,
      mot_de_passe        VARCHAR(255) NOT NULL,
      totp_secret         VARCHAR(255) NULL,
      totp_attente        VARCHAR(255) NULL,
      totp_dernier_pas    BIGINT       NOT NULL DEFAULT 0,
      jeton_session       CHAR(32)     NOT NULL,
      echecs              INT          NOT NULL DEFAULT 0,
      verrou_jusqua       DATETIME     NULL,
      derniere_connexion  DATETIME     NULL,
      date_creation       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS cles_acces (
      id                   INT AUTO_INCREMENT PRIMARY KEY,
      utilisateur_id       INT           NOT NULL,
      credential_id        VARBINARY(255) NOT NULL UNIQUE,
      cle_publique         BLOB          NOT NULL,
      compteur             BIGINT        NOT NULL DEFAULT 0,
      nom                  VARCHAR(60)   NOT NULL,
      date_creation        DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
      derniere_utilisation DATETIME      NULL,
      FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS journal_securite (
      id             INT AUTO_INCREMENT PRIMARY KEY,
      utilisateur_id INT          NULL,
      evenement      VARCHAR(40)  NOT NULL,
      detail         VARCHAR(120) NOT NULL DEFAULT '',
      adresse_ip     VARCHAR(45)  NOT NULL DEFAULT '',
      date_evt       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
      INDEX idx_journal_util (utilisateur_id, date_evt),
      FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id) ON DELETE CASCADE
    )""",
]
_schema_ok = False


def assurer_schema():
    """Crée les tables si besoin, puis le premier agent à partir de ADMIN_IDENTIFIANT / ADMIN_MOT_DE_PASSE."""
    global _schema_ok
    if _schema_ok:
        return
    base = db.get_db()
    with base.cursor() as cur:
        for sql in SCHEMA:
            cur.execute(sql)
        cur.execute("SELECT COUNT(*) AS n FROM utilisateurs")
        vide = cur.fetchone()["n"] == 0
        mdp = os.environ.get("ADMIN_MOT_DE_PASSE", "")
        if vide and mdp:
            ident = normaliser_identifiant(os.environ.get("ADMIN_IDENTIFIANT", "admin"))
            # INSERT IGNORE : si deux pods démarrent ensemble, un seul crée le compte.
            cur.execute(
                "INSERT IGNORE INTO utilisateurs (identifiant, mot_de_passe, jeton_session) VALUES (%s, %s, %s)",
                (ident, generate_password_hash(mdp), secrets.token_hex(16)),
            )
    base.commit()
    _schema_ok = True


# ---------- Chiffrement du secret TOTP en base ----------

@lru_cache(maxsize=1)
def _fernet():
    """Clé dérivée de SECRET_KEY : une fuite de la base seule ne livre pas les secrets TOTP."""
    cle = hashlib.sha256(b"minibanque-totp:" + current_app.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(cle))


def chiffrer(texte):
    return _fernet().encrypt(texte.encode()).decode()


def dechiffrer(texte):
    try:
        return _fernet().decrypt(texte.encode()).decode()
    except (InvalidToken, AttributeError):
        return None


# ---------- Accès aux données ----------

class ErreurAuth(Exception):
    pass


def normaliser_identifiant(valeur):
    return (valeur or "").strip().lower()[:50]


def _un(sql, params=()):
    with db.get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _tous(sql, params=()):
    with db.get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _ecrire(sql, params=()):
    base = db.get_db()
    with base.cursor() as cur:
        cur.execute(sql, params)
        n = cur.rowcount
    base.commit()
    return n


def get_utilisateur(uid):
    return _un("SELECT *, (verrou_jusqua IS NOT NULL AND verrou_jusqua > NOW()) AS verrouille "
               "FROM utilisateurs WHERE id = %s", (uid,))


def cles_de(uid):
    return _tous("SELECT * FROM cles_acces WHERE utilisateur_id = %s ORDER BY date_creation", (uid,))


def journaliser(uid, evenement, detail=""):
    try:
        _ecrire("INSERT INTO journal_securite (utilisateur_id, evenement, detail, adresse_ip) VALUES (%s, %s, %s, %s)",
                (uid, evenement, detail[:120], (request.remote_addr or "")[:45]))
    except pymysql.MySQLError:
        pass  # le journal ne doit jamais bloquer une connexion


def _echec(u, evenement):
    """Compte un échec ; verrouille le compte après ESSAIS_MAX échecs consécutifs."""
    _ecrire("UPDATE utilisateurs SET echecs = echecs + 1, "
            "verrou_jusqua = IF(echecs >= %s, NOW() + INTERVAL %s MINUTE, verrou_jusqua) WHERE id = %s",
            (ESSAIS_MAX, VERROU_MINUTES, u["id"]))
    journaliser(u["id"], evenement)
    u = get_utilisateur(u["id"])
    if u["verrouille"]:
        journaliser(u["id"], "compte_verrouille", f"{VERROU_MINUTES} min")
        return f"Trop d'essais. Par sécurité, le compte est bloqué pendant {VERROU_MINUTES} minutes."
    reste = ESSAIS_MAX - u["echecs"]
    return f"Il reste {reste} essai{'s' if reste > 1 else ''} avant le blocage temporaire du compte." if reste <= 3 else None


def valider_mot_de_passe(mdp, identifiant=""):
    if len(mdp) < MDP_LONGUEUR_MIN:
        raise ErreurAuth(f"Le mot de passe doit contenir au moins {MDP_LONGUEUR_MIN} caractères.")
    if len(mdp) > 128:
        raise ErreurAuth("Le mot de passe dépasse 128 caractères.")
    if identifiant and identifiant.lower() in mdp.lower():
        raise ErreurAuth("Le mot de passe ne doit pas contenir l'identifiant.")
    familles = sum(bool(re.search(m, mdp)) for m in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if familles < 3:
        raise ErreurAuth("Utilisez au moins trois sortes de caractères : minuscules, majuscules, chiffres, symboles.")


# ---------- Session ----------

def _ouvrir_session(u, methode):
    """Connexion terminée : nouvelle session (contre la fixation de session)."""
    suite = session.get("suite")
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    session["jeton"] = u["jeton_session"]
    session["vu"] = int(time.time())
    _ecrire("UPDATE utilisateurs SET echecs = 0, verrou_jusqua = NULL, derniere_connexion = NOW() WHERE id = %s",
            (u["id"],))
    journaliser(u["id"], "connexion", methode)
    return suite if _suite_sure(suite) else url_for("vue_ensemble")


def _suite_sure(url):
    """N'accepte que les chemins internes (pas de redirection vers un autre site)."""
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return False
    return not urlsplit(url).netloc


def _etape2():
    """Utilisateur qui a passé le mot de passe et doit encore valider le second facteur."""
    etat = session.get("etape2")
    if not etat or time.time() - etat.get("t", 0) > ETAPE2_SECONDES:
        session.pop("etape2", None)
        return None
    u = get_utilisateur(etat["uid"])
    if u is None or u["verrouille"]:
        session.pop("etape2", None)
        return None
    return u


def garde():
    """Appelé avant chaque requête : impose la connexion sauf sur les pages publiques."""
    if request.endpoint in ("health", "ready", "static"):
        return None                     # sondes Kubernetes : jamais bloquées, ne touchent pas aux tables
    assurer_schema()
    g.utilisateur = None
    uid = session.get("uid")
    if uid:
        u = get_utilisateur(uid)
        inactif = time.time() - session.get("vu", 0) > INACTIVITE_MINUTES * 60
        if u is None or not hmac.compare_digest(u["jeton_session"], session.get("jeton", "")):
            session.clear()
        elif inactif:
            session.clear()
            flash("Votre session a expiré après une période d'inactivité. Reconnectez-vous.", "erreur")
        else:
            session["vu"] = int(time.time())
            g.utilisateur = u
    if g.utilisateur or request.endpoint in PUBLIQUES:
        return None
    if request.method == "GET" and request.endpoint:
        session["suite"] = request.full_path.rstrip("?")
    if request.is_json or request.path.startswith("/securite/cle"):
        return jsonify(erreur="Session expirée. Reconnectez-vous."), 401
    return redirect(url_for("auth.connexion"))


# ---------- Étape 1 : mot de passe ----------

@bp.route("/connexion", methods=["GET", "POST"])
def connexion():
    if g.get("utilisateur"):
        return redirect(url_for("vue_ensemble"))
    aucun_agent = _un("SELECT COUNT(*) AS n FROM utilisateurs")["n"] == 0
    identifiant = ""
    if request.method == "POST":
        identifiant = normaliser_identifiant(request.form.get("identifiant"))
        mdp = request.form.get("mot_de_passe", "")
        u = _un("SELECT *, (verrou_jusqua IS NOT NULL AND verrou_jusqua > NOW()) AS verrouille "
                "FROM utilisateurs WHERE identifiant = %s", (identifiant,))
        if u is None:
            check_password_hash(_HACHE_FACTICE, mdp)
            flash("Identifiant ou mot de passe incorrect.", "erreur")
        elif u["verrouille"]:
            check_password_hash(_HACHE_FACTICE, mdp)
            flash(f"Trop d'essais. Par sécurité, le compte est bloqué pendant {VERROU_MINUTES} minutes au plus.", "erreur")
        elif not check_password_hash(u["mot_de_passe"], mdp):
            flash("Identifiant ou mot de passe incorrect.", "erreur")
            avis = _echec(u, "mot_de_passe_incorrect")
            if avis:
                flash(avis, "erreur")
        else:
            suite = session.get("suite")
            session.clear()                       # on repart d'une session neuve
            session["suite"] = suite
            session["etape2"] = {"uid": u["id"], "t": int(time.time())}
            if not u["totp_secret"]:
                return redirect(url_for("auth.configuration"))
            return redirect(url_for("auth.verification"))
        return render_template("auth/connexion.html", identifiant=identifiant, aucun_agent=aucun_agent), 401
    return render_template("auth/connexion.html", identifiant=identifiant, aucun_agent=aucun_agent)


@bp.post("/connexion/annuler")
def annuler():
    session.pop("etape2", None)
    return redirect(url_for("auth.connexion"))


@bp.post("/deconnexion")
def deconnexion():
    if g.get("utilisateur"):
        journaliser(g.utilisateur["id"], "deconnexion")
    session.clear()
    flash("Vous êtes déconnecté. À bientôt.", "succes")
    return redirect(url_for("auth.connexion"))


# ---------- Étape 2 : code TOTP ou clé d'accès ----------

@bp.get("/connexion/verification")
def verification():
    u = _etape2()
    if u is None:
        flash("Recommencez la connexion : le délai de vérification est dépassé.", "erreur")
        return redirect(url_for("auth.connexion"))
    if not u["totp_secret"]:
        return redirect(url_for("auth.configuration"))
    return render_template("auth/verification.html", u=u, nb_cles=len(cles_de(u["id"])),
                           reste=ETAPE2_SECONDES - int(time.time() - session["etape2"]["t"]))


def _pas_totp_valide(secret, code, dernier_pas):
    """Renvoie le pas de temps (30 s) du code s'il est valide et pas déjà utilisé, sinon None."""
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    totp = pyotp.TOTP(secret)
    maintenant = int(time.time())
    pas_actuel = maintenant // totp.interval
    for decalage in (-1, 0, 1):                 # tolère 30 s de décalage d'horloge
        if hmac.compare_digest(totp.at(maintenant, decalage), code):
            pas = pas_actuel + decalage
            return pas if pas > dernier_pas else None   # un code ne sert qu'une fois
    return None


@bp.post("/connexion/verification")
def verifier_code():
    u = _etape2()
    if u is None or not u["totp_secret"]:
        flash("Recommencez la connexion : le délai de vérification est dépassé.", "erreur")
        return redirect(url_for("auth.connexion"))
    secret = dechiffrer(u["totp_secret"])
    pas = _pas_totp_valide(secret, request.form.get("code"), u["totp_dernier_pas"]) if secret else None
    if pas is None:
        flash("Code incorrect ou déjà utilisé. Saisissez le code affiché maintenant dans votre application.", "erreur")
        avis = _echec(u, "code_incorrect")
        if avis:
            flash(avis, "erreur")
        if get_utilisateur(u["id"])["verrouille"]:
            session.pop("etape2", None)
            return redirect(url_for("auth.connexion"))
        return redirect(url_for("auth.verification"))
    _ecrire("UPDATE utilisateurs SET totp_dernier_pas = %s WHERE id = %s", (pas, u["id"]))
    return redirect(_ouvrir_session(u, "code d'application"))


# ---------- Première connexion : activer l'application d'authentification ----------

def _qr_svg(uri):
    image = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    svg = image.to_string(encoding="unicode")
    return Markup(re.sub(r"<\?xml[^>]*\?>", "", svg).replace("<svg ", '<svg role="img" aria-label="Code QR à scanner" ', 1))


@bp.route("/connexion/configuration", methods=["GET", "POST"])
def configuration():
    u = _etape2()
    if u is None:
        flash("Recommencez la connexion : le délai est dépassé.", "erreur")
        return redirect(url_for("auth.connexion"))
    if u["totp_secret"]:
        return redirect(url_for("auth.verification"))
    secret = dechiffrer(u["totp_attente"]) if u["totp_attente"] else None
    if secret is None:
        secret = pyotp.random_base32()
        _ecrire("UPDATE utilisateurs SET totp_attente = %s WHERE id = %s", (chiffrer(secret), u["id"]))

    if request.method == "POST":
        pas = _pas_totp_valide(secret, request.form.get("code"), u["totp_dernier_pas"])
        if pas is None:
            flash("Ce code ne correspond pas. Vérifiez que l'heure du téléphone est automatique, puis saisissez le nouveau code.", "erreur")
            avis = _echec(u, "code_incorrect")
            if avis:
                flash(avis, "erreur")
            if get_utilisateur(u["id"])["verrouille"]:
                session.pop("etape2", None)
                return redirect(url_for("auth.connexion"))
        else:
            _ecrire("UPDATE utilisateurs SET totp_secret = totp_attente, totp_attente = NULL, totp_dernier_pas = %s "
                    "WHERE id = %s", (pas, u["id"]))
            journaliser(u["id"], "double_authentification_activee")
            _ouvrir_session(get_utilisateur(u["id"]), "code d'application (activation)")
            flash("Double authentification activée. Ajoutez maintenant Face ID ou l'empreinte de cet appareil "
                  "pour vous connecter plus vite.", "succes")
            return redirect(url_for("auth.securite"))
        # Le délai de l'étape 2 repart : l'agent est en train d'installer l'application.
        session["etape2"] = {"uid": u["id"], "t": int(time.time())}

    uri = pyotp.TOTP(secret).provisioning_uri(name=u["identifiant"], issuer_name=EMETTEUR_TOTP)
    return render_template("auth/configuration.html", u=u, qr=_qr_svg(uri),
                           secret_groupes=" ".join(secret[i:i + 4] for i in range(0, len(secret), 4)))


# ---------- Clés d'accès (Face ID, Touch ID, empreinte, Windows Hello) ----------

def _rp():
    """Identité du site pour WebAuthn : le nom d'hôte (pas d'adresse IP) et l'origine exacte."""
    rp_id = os.environ.get("WEBAUTHN_RP_ID") or request.host.split(":")[0]
    origine = os.environ.get("WEBAUTHN_ORIGIN") or request.host_url.rstrip("/")
    return rp_id, origine


def _b64(octets):
    return base64.urlsafe_b64encode(octets).rstrip(b"=").decode()


@bp.post("/connexion/cle/options")
def cle_connexion_options():
    u = _etape2()
    if u is None:
        return jsonify(erreur="Le délai est dépassé. Recommencez la connexion."), 401
    cles = cles_de(u["id"])
    if not cles:
        return jsonify(erreur="Aucune clé d'accès enregistrée pour ce compte."), 400
    rp_id, _ = _rp()
    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[PublicKeyCredentialDescriptor(id=c["credential_id"]) for c in cles],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    session["defi_connexion"] = _b64(options.challenge)
    return current_app.response_class(options_to_json(options), mimetype="application/json")


@bp.post("/connexion/cle/verifier")
def cle_connexion_verifier():
    u = _etape2()
    defi = session.pop("defi_connexion", None)
    if u is None or defi is None:
        return jsonify(erreur="Le délai est dépassé. Recommencez la connexion."), 401
    donnees = request.get_json(silent=True) or {}
    rp_id, origine = _rp()
    try:
        cle = _un("SELECT * FROM cles_acces WHERE utilisateur_id = %s AND credential_id = %s",
                  (u["id"], base64.urlsafe_b64decode(donnees.get("rawId", "") + "==")))
        if cle is None:
            raise ValueError("clé inconnue")
        resultat = verify_authentication_response(
            credential=donnees, expected_challenge=base64.urlsafe_b64decode(defi + "=="),
            expected_rp_id=rp_id, expected_origin=origine,
            credential_public_key=cle["cle_publique"], credential_current_sign_count=cle["compteur"],
            require_user_verification=True,
        )
    except Exception as e:  # signature, origine, défi ou compteur invalides
        current_app.logger.warning("Échec WebAuthn (connexion) : %s", e)
        avis = _echec(u, "cle_refusee")
        message = "La vérification Face ID ou empreinte a échoué. Réessayez ou utilisez le code de l'application."
        return jsonify(erreur=" ".join(filter(None, [message, avis]))), 400
    _ecrire("UPDATE cles_acces SET compteur = %s, derniere_utilisation = NOW() WHERE id = %s",
            (resultat.new_sign_count, cle["id"]))
    return jsonify(suite=_ouvrir_session(u, f"clé d'accès « {cle['nom']} »"))


# ---------- Page Sécurité (connecté) ----------

NOMS_EVENEMENTS = {
    "connexion": "Connexion réussie",
    "deconnexion": "Déconnexion",
    "mot_de_passe_incorrect": "Mot de passe incorrect",
    "code_incorrect": "Code d'application incorrect",
    "cle_refusee": "Face ID ou empreinte refusé",
    "compte_verrouille": "Compte bloqué temporairement",
    "double_authentification_activee": "Double authentification activée",
    "cle_ajoutee": "Clé d'accès ajoutée",
    "cle_supprimee": "Clé d'accès supprimée",
    "mot_de_passe_modifie": "Mot de passe modifié",
}
ALERTES = {"mot_de_passe_incorrect", "code_incorrect", "cle_refusee", "compte_verrouille"}


@bp.get("/securite")
def securite():
    u = g.utilisateur
    journal = _tous("SELECT * FROM journal_securite WHERE utilisateur_id = %s ORDER BY date_evt DESC, id DESC LIMIT 10",
                    (u["id"],))
    for e in journal:
        e["nom"] = NOMS_EVENEMENTS.get(e["evenement"], e["evenement"])
        e["alerte"] = e["evenement"] in ALERTES
    return render_template("auth/securite.html", page="securite", u=u, cles=cles_de(u["id"]), journal=journal,
                           inactivite=INACTIVITE_MINUTES, mdp_min=MDP_LONGUEUR_MIN)


@bp.post("/securite/cle/options")
def cle_ajout_options():
    u = g.utilisateur
    rp_id, _ = _rp()
    options = generate_registration_options(
        rp_id=rp_id, rp_name="MiniBanque",
        user_id=f"minibanque-agent-{u['id']}".encode(), user_name=u["identifiant"],
        user_display_name=u["identifiant"],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=c["credential_id"]) for c in cles_de(u["id"])],
    )
    session["defi_ajout"] = _b64(options.challenge)
    return current_app.response_class(options_to_json(options), mimetype="application/json")


@bp.post("/securite/cle/enregistrer")
def cle_ajout_enregistrer():
    u = g.utilisateur
    defi = session.pop("defi_ajout", None)
    donnees = request.get_json(silent=True) or {}
    nom = re.sub(r"\s+", " ", str(donnees.pop("nom", "") or "")).strip()[:60] or "Cet appareil"
    if defi is None:
        return jsonify(erreur="Demande expirée. Recommencez."), 400
    rp_id, origine = _rp()
    try:
        resultat = verify_registration_response(
            credential=donnees, expected_challenge=base64.urlsafe_b64decode(defi + "=="),
            expected_rp_id=rp_id, expected_origin=origine, require_user_verification=True,
        )
        _ecrire("INSERT INTO cles_acces (utilisateur_id, credential_id, cle_publique, compteur, nom) "
                "VALUES (%s, %s, %s, %s, %s)",
                (u["id"], resultat.credential_id, resultat.credential_public_key, resultat.sign_count, nom))
    except pymysql.err.IntegrityError:
        return jsonify(erreur="Cette clé d'accès est déjà enregistrée."), 400
    except Exception as e:
        current_app.logger.warning("Échec WebAuthn (ajout) : %s", e)
        return jsonify(erreur="L'appareil n'a pas pu être enregistré. Réessayez."), 400
    journaliser(u["id"], "cle_ajoutee", nom)
    flash(f"« {nom} » est prêt : à la prochaine connexion, choisissez Face ID ou empreinte.", "succes")
    return jsonify(suite=url_for("auth.securite"))


@bp.post("/securite/cle/<int:cle_id>/supprimer")
def cle_supprimer(cle_id):
    u = g.utilisateur
    cle = _un("SELECT * FROM cles_acces WHERE id = %s AND utilisateur_id = %s", (cle_id, u["id"]))
    if cle and _ecrire("DELETE FROM cles_acces WHERE id = %s", (cle_id,)):
        journaliser(u["id"], "cle_supprimee", cle["nom"])
        flash(f"« {cle['nom']} » ne peut plus servir à se connecter.", "succes")
    return redirect(url_for("auth.securite"))


@bp.post("/securite/mot-de-passe")
def changer_mot_de_passe():
    u = g.utilisateur
    actuel = request.form.get("actuel", "")
    nouveau = request.form.get("nouveau", "")
    try:
        if not check_password_hash(u["mot_de_passe"], actuel):
            raise ErreurAuth("Le mot de passe actuel est incorrect.")
        if nouveau != request.form.get("confirmation", ""):
            raise ErreurAuth("La confirmation ne correspond pas au nouveau mot de passe.")
        if nouveau == actuel:
            raise ErreurAuth("Le nouveau mot de passe doit être différent de l'actuel.")
        valider_mot_de_passe(nouveau, u["identifiant"])
    except ErreurAuth as e:
        flash(str(e), "erreur")
        return redirect(url_for("auth.securite") + "#mot-de-passe")
    jeton = secrets.token_hex(16)   # nouveau jeton : les autres sessions ouvertes sont fermées
    _ecrire("UPDATE utilisateurs SET mot_de_passe = %s, jeton_session = %s WHERE id = %s",
            (generate_password_hash(nouveau), jeton, u["id"]))
    session["jeton"] = jeton
    journaliser(u["id"], "mot_de_passe_modifie")
    flash("Mot de passe modifié. Les autres appareils connectés ont été déconnectés.", "succes")
    return redirect(url_for("auth.securite"))


# ---------- Commandes d'administration (kubectl exec ... -- flask --app app ...) ----------

def _demander_mdp(identifiant):
    while True:
        mdp = click.prompt("Mot de passe", hide_input=True, confirmation_prompt="Confirmer le mot de passe")
        try:
            valider_mot_de_passe(mdp, identifiant)
            return mdp
        except ErreurAuth as e:
            click.echo(str(e))


@bp.cli.command("creer-agent")
@click.argument("identifiant")
def creer_agent(identifiant):
    """Crée un compte agent (le mot de passe est demandé, jamais passé en argument)."""
    ident = normaliser_identifiant(identifiant)
    if not re.fullmatch(r"[a-z0-9._-]{3,50}", ident):
        raise click.ClickException("Identifiant : 3 à 50 caractères parmi a-z, 0-9, point, tiret, soulignement.")
    assurer_schema()
    if _un("SELECT id FROM utilisateurs WHERE identifiant = %s", (ident,)):
        raise click.ClickException(f"L'agent {ident} existe déjà.")
    _ecrire("INSERT INTO utilisateurs (identifiant, mot_de_passe, jeton_session) VALUES (%s, %s, %s)",
            (ident, generate_password_hash(_demander_mdp(ident)), secrets.token_hex(16)))
    click.echo(f"Agent {ident} créé. À sa première connexion, il activera l'application d'authentification.")


@bp.cli.command("reinitialiser-2fa")
@click.argument("identifiant")
def reinitialiser_2fa(identifiant):
    """Téléphone perdu : efface le code d'application et les clés d'accès de l'agent, et le débloque."""
    assurer_schema()
    u = _un("SELECT id FROM utilisateurs WHERE identifiant = %s", (normaliser_identifiant(identifiant),))
    if u is None:
        raise click.ClickException("Agent introuvable.")
    _ecrire("DELETE FROM cles_acces WHERE utilisateur_id = %s", (u["id"],))
    _ecrire("UPDATE utilisateurs SET totp_secret = NULL, totp_attente = NULL, echecs = 0, verrou_jusqua = NULL, "
            "jeton_session = %s WHERE id = %s", (secrets.token_hex(16), u["id"]))
    click.echo("Double authentification effacée : l'agent la réactivera à sa prochaine connexion.")


@bp.cli.command("changer-mot-de-passe")
@click.argument("identifiant")
def changer_mdp_cli(identifiant):
    """Mot de passe oublié : en définit un nouveau et débloque le compte."""
    assurer_schema()
    ident = normaliser_identifiant(identifiant)
    u = _un("SELECT id FROM utilisateurs WHERE identifiant = %s", (ident,))
    if u is None:
        raise click.ClickException("Agent introuvable.")
    _ecrire("UPDATE utilisateurs SET mot_de_passe = %s, echecs = 0, verrou_jusqua = NULL, jeton_session = %s "
            "WHERE id = %s", (generate_password_hash(_demander_mdp(ident)), secrets.token_hex(16), u["id"]))
    click.echo("Mot de passe changé.")
