"""MiniBanque : inscription et connexion des clients.

- Inscription en ligne : le client ouvre son accès et reçoit un compte chèques et une carte client.
- Connexion avec courriel (ou numéro de carte client) + mot de passe : un seul facteur, par défaut.
- Options dans Paramètres > Sécurité :
    * validation en deux étapes (code d'une application d'authentification, TOTP) ;
    * Face ID, Touch ID, empreinte ou Windows Hello (clé d'accès WebAuthn), qui permet aussi de se
      connecter directement, sans mot de passe, comme dans les applications des grandes banques.
- Blocage 15 min après 5 échecs depuis la même adresse IP pour un même client (et après 20 échecs au total
  pour le client) : un inconnu ne peut pas verrouiller le compte d'un autre depuis chez lui.
- Le courriel doit être vérifié (code à 6 chiffres) avant de recevoir des virements Interac.
- Déconnexion après 15 min d'inactivité, jeton anti-CSRF.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import date
from decimal import Decimal
from functools import lru_cache
from urllib.parse import urlsplit

import click
import pymysql
import pyotp
import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet, InvalidToken
from flask import (Blueprint, current_app, flash, g, has_request_context, jsonify, redirect, render_template,
                   request, session, url_for)
from markupsafe import Markup
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)
from werkzeug.security import check_password_hash, generate_password_hash

import banque
import db
from db import ErreurMetier

bp = Blueprint("auth", __name__, cli_group=None)

ESSAIS_MAX = int(os.environ.get("AUTH_ESSAIS_MAX", "5"))            # échecs avant blocage, par client et par adresse IP
ESSAIS_COMPTE_MAX = int(os.environ.get("AUTH_ESSAIS_COMPTE_MAX", "20"))   # échecs avant blocage, toutes adresses confondues
VERROU_MINUTES = int(os.environ.get("AUTH_VERROU_MINUTES", "15"))
INACTIVITE_MINUTES = int(os.environ.get("SESSION_INACTIVITE_MINUTES", "15"))
ETAPE2_SECONDES = 300
MDP_MIN = 10
CODE_COURRIEL_MINUTES = 15
CODE_COURRIEL_ESSAIS = 5
MDP_COURANTS = {"motdepasse", "password", "azerty", "azertyuiop", "qwerty", "qwertyuiop", "minibanque", "bienvenue",
                "administrateur", "soleil", "canada", "quebec", "montreal", "motdepasse"}
BONUS_BIENVENUE = Decimal(os.environ.get("BONUS_BIENVENUE", "1000"))

PUBLIQUES = {"health", "ready", "static", "auth.connexion", "auth.inscription", "auth.verification",
             "auth.verifier_code", "auth.cle_connexion_options", "auth.cle_connexion_verifier", "auth.annuler"}

_HACHE_FACTICE = generate_password_hash("mot-de-passe-factice-pour-le-temps-constant")


# ---------- Chiffrement du secret TOTP ----------

@lru_cache(maxsize=1)
def _fernet():
    cle = hashlib.sha256(b"minibanque-totp:" + current_app.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(cle))


def chiffrer(texte):
    return _fernet().encrypt(texte.encode()).decode()


def dechiffrer(texte):
    try:
        return _fernet().decrypt(texte.encode()).decode()
    except (InvalidToken, AttributeError):
        return None


# ---------- Clients ----------

def _ip():
    return ((request.remote_addr if has_request_context() else "") or "")[:45]


def get_client(cid):
    """Le client, avec `verrouille` vrai si son accès est bloqué (au total, ou depuis cette adresse IP)."""
    return db.un(
        "SELECT cl.*, ((cl.verrou_jusqua IS NOT NULL AND cl.verrou_jusqua > NOW()) OR EXISTS ("
        "SELECT 1 FROM tentatives_connexion t WHERE t.client_id = cl.id AND t.adresse_ip = %s "
        "AND t.verrou_jusqua IS NOT NULL AND t.verrou_jusqua > NOW())) AS verrouille, "
        "(cl.code_courriel_exp IS NOT NULL AND cl.code_courriel_exp > NOW()) AS code_actif, "
        "COALESCE(TIMESTAMPDIFF(SECOND, NOW(), cl.code_courriel_exp), 0) AS code_reste "
        "FROM clients cl WHERE cl.id = %s", (_ip(), cid))


def cles_de(cid):
    return db.tous("SELECT * FROM cles_acces_clients WHERE client_id = %s ORDER BY date_creation", (cid,))


def journaliser(cid, evenement, detail=""):
    try:
        db.ecrire("INSERT INTO journal_connexions (client_id, evenement, detail, adresse_ip) VALUES (%s, %s, %s, %s)",
                  (cid, evenement, detail[:140], (request.remote_addr or "")[:45]))
    except pymysql.MySQLError:
        pass


def valider_mot_de_passe(mdp, courriel="", champ="mot_de_passe"):
    if len(mdp) < MDP_MIN:
        raise ErreurMetier(f"Le mot de passe doit avoir au moins {MDP_MIN} caractères.", champ)
    if len(mdp) > 128:
        raise ErreurMetier("Le mot de passe dépasse 128 caractères.", champ)
    if not (re.search(r"[A-Za-zÀ-ÿ]", mdp) and re.search(r"\d", mdp)):
        raise ErreurMetier("Le mot de passe doit contenir au moins une lettre et un chiffre.", champ)
    if re.sub(r"[\d\W_]+", "", mdp.lower()) in MDP_COURANTS:
        raise ErreurMetier("Ce mot de passe est trop courant : choisissez-en un plus original.", champ)
    local = courriel.split("@")[0].lower()
    if len(local) >= 4 and local in mdp.lower():
        raise ErreurMetier("Le mot de passe ne doit pas contenir votre courriel.", champ)


NOM = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ' -]{1,50}")


def creer_client(form, bonus=BONUS_BIENVENUE, verifie=False):
    """Inscription : client + carte client + compte chèques (avec un dépôt de bienvenue de démonstration)."""
    prenom = re.sub(r"\s+", " ", form.get("prenom", "")).strip()
    nom = re.sub(r"\s+", " ", form.get("nom", "")).strip()
    if not NOM.fullmatch(prenom):
        raise ErreurMetier("Indiquez votre prénom (lettres seulement).", "prenom")
    if not NOM.fullmatch(nom):
        raise ErreurMetier("Indiquez votre nom (lettres seulement).", "nom")
    courriel = banque.normaliser_courriel(form.get("courriel"), "courriel")
    if db.un("SELECT 1 AS x FROM clients WHERE courriel = %s", (courriel,)):
        raise ErreurMetier("Un accès existe déjà avec ce courriel : connectez-vous.", "courriel")
    telephone = (form.get("telephone") or "").strip()
    if telephone and not re.fullmatch(r"[0-9+()\-.\s]{10,20}", telephone):
        raise ErreurMetier("Numéro de téléphone invalide, par exemple 418 555-0123.", "telephone")
    try:
        naissance = date.fromisoformat(form.get("date_naissance", ""))
    except ValueError:
        raise ErreurMetier("Indiquez votre date de naissance.", "date_naissance")
    if banque.age(naissance) < 18:
        raise ErreurMetier("Il faut avoir 18 ans ou plus pour ouvrir un accès en ligne.", "date_naissance")
    if banque.age(naissance) > 120:
        raise ErreurMetier("Date de naissance invalide.", "date_naissance")
    mdp = form.get("mot_de_passe", "")
    valider_mot_de_passe(mdp, courriel)
    if mdp != form.get("confirmation", ""):
        raise ErreurMetier("Les deux mots de passe ne sont pas identiques.", "confirmation")
    if not form.get("conditions"):
        raise ErreurMetier("Acceptez les conditions d'utilisation pour continuer.", "conditions")
    carte = banque.nouveau_numero_carte("500099")

    def faire(cur):
        cur.execute("INSERT INTO clients (prenom, nom, courriel, telephone, date_naissance, numero_carte, mot_de_passe, "
                    "jeton_session, courriel_verifie) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (prenom, nom, courriel, telephone, naissance, carte, generate_password_hash(mdp), secrets.token_hex(16),
                     1 if verifie else 0))
        cid = cur.lastrowid
        cheques = banque.creer_compte(cur, cid, "CHEQUES")
        if bonus > 0:
            banque._appliquer(cur, cheques, bonus, False, "BIENVENUE", "Dépôt de bienvenue (démonstration)",
                              banque.nouvelle_reference("BI"))
        return cid
    try:
        return banque._transaction(faire)
    except pymysql.err.IntegrityError:
        raise ErreurMetier("Un accès existe déjà avec ce courriel : connectez-vous.", "courriel")


_demo_ok = False


def assurer_demo():
    """Client de démonstration (DEMO_COURRIEL / DEMO_MOT_DE_PASSE), avec des comptes et un historique."""
    global _demo_ok
    if _demo_ok:
        return
    _demo_ok = True
    courriel, mdp = os.environ.get("DEMO_COURRIEL", "").strip().lower(), os.environ.get("DEMO_MOT_DE_PASSE", "")
    if not courriel or not mdp or db.un("SELECT 1 AS x FROM clients WHERE courriel = %s", (courriel,)):
        return
    try:
        cid = creer_client({"prenom": "Alex", "nom": "Démo", "courriel": courriel, "telephone": "418 555-0100",
                            "date_naissance": "1995-05-12", "mot_de_passe": mdp, "confirmation": mdp, "conditions": "1"},
                           bonus=Decimal("2500"), verifie=True)
    except ErreurMetier as e:
        current_app.logger.warning("Client de démonstration non créé : %s", e)
        return
    client = get_client(cid)
    cheques = banque.comptes(cid)[0]
    banque.ouvrir_compte(client, {"type": "EPARGNE", "surnom": "Fonds d'urgence", "source": cheques["id"], "depot": "800"})
    banque.ouvrir_compte(client, {"type": "CREDIT", "limite": "2500"})
    carte = [c for c in banque.comptes(cid) if c["type"] == "CREDIT"][0]
    for marchand, m in (("IGA Chicoutimi", "86,42"), ("Tim Hortons", "7,85"), ("Amazon.ca", "54,99")):
        banque.achat_demo(client, carte["id"], marchand, m)
    banque.ajouter_beneficiaire(client, "HYDRO", "299004417781", "Appartement")
    banque.ajouter_beneficiaire(client, "VIDEOTRON", "4815162342", "")
    benef = banque.beneficiaires(cid)[0]
    banque.executer_facture(client, {"beneficiaire": benef["id"], "source": cheques["id"], "montant": "92,15"})


# ---------- Session ----------

def _suite_sure(url):
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return False
    return not urlsplit(url).netloc


def _ouvrir_session(c, methode):
    suite = session.get("suite")
    session.clear()
    session.permanent = True
    session["uid"] = c["id"]
    session["jeton"] = c["jeton_session"]
    session["vu"] = int(time.time())
    db.ecrire("UPDATE clients SET echecs = 0, verrou_jusqua = NULL, derniere_connexion = NOW() WHERE id = %s", (c["id"],))
    db.ecrire("DELETE FROM tentatives_connexion WHERE client_id = %s AND adresse_ip = %s", (c["id"], _ip()))
    journaliser(c["id"], "connexion", methode)
    return suite if _suite_sure(suite) else url_for("accueil")


def _echec(c, evenement):
    """Compte un échec pour (client, adresse IP) et pour le client ; bloque l'accès au seuil."""
    expire = "verrou_jusqua IS NOT NULL AND verrou_jusqua <= NOW()"
    db.ecrire("INSERT INTO tentatives_connexion (client_id, adresse_ip, echecs) VALUES (%s, %s, 1) "
              "ON DUPLICATE KEY UPDATE echecs = IF(" + expire + ", 1, echecs + 1), "
              "verrou_jusqua = IF(echecs >= %s, NOW() + INTERVAL %s MINUTE, verrou_jusqua)",
              (c["id"], _ip(), ESSAIS_MAX, VERROU_MINUTES))
    db.ecrire("UPDATE clients SET echecs = IF(" + expire + ", 1, echecs + 1), "
              "verrou_jusqua = IF(echecs >= %s, NOW() + INTERVAL %s MINUTE, verrou_jusqua) WHERE id = %s",
              (ESSAIS_COMPTE_MAX, VERROU_MINUTES, c["id"]))
    journaliser(c["id"], evenement)
    c = get_client(c["id"])
    if c["verrouille"]:
        journaliser(c["id"], "acces_bloque", f"{VERROU_MINUTES} min")
        return f"Trop d'essais. Par sécurité, l'accès est bloqué pendant {VERROU_MINUTES} minutes depuis cette adresse."
    ligne = db.un("SELECT echecs FROM tentatives_connexion WHERE client_id = %s AND adresse_ip = %s", (c["id"], _ip()))
    reste = ESSAIS_MAX - (ligne["echecs"] if ligne else 0)
    return f"Il reste {reste} essai{'s' if reste > 1 else ''} avant le blocage temporaire de l'accès." if reste <= 3 else None


def _etape2():
    etat = session.get("etape2")
    if not etat or time.time() - etat.get("t", 0) > ETAPE2_SECONDES:
        session.pop("etape2", None)
        return None
    c = get_client(etat["uid"])
    if c is None or c["verrouille"]:
        session.pop("etape2", None)
        return None
    return c


def garde():
    if request.endpoint in ("health", "ready", "static"):
        return None
    db.assurer_schema()
    assurer_demo()
    g.client = None
    uid = session.get("uid")
    if uid:
        c = get_client(uid)
        if c is None or not hmac.compare_digest(c["jeton_session"], session.get("jeton", "")):
            session.clear()
        elif time.time() - session.get("vu", 0) > INACTIVITE_MINUTES * 60:
            session.clear()
            flash("Votre session a pris fin après une période d'inactivité. Reconnectez-vous.", "erreur")
        else:
            session["vu"] = int(time.time())
            g.client = c
    if g.client or request.endpoint in PUBLIQUES:
        return None
    if request.method == "GET" and request.endpoint:
        session["suite"] = request.full_path.rstrip("?")
    if request.is_json:
        return jsonify(erreur="Session expirée. Reconnectez-vous."), 401
    return redirect(url_for("auth.connexion"))


def _signaler(e):
    flash(str(e), "erreur")
    if e.champ:
        flash(e.champ, "champ")


# ---------- Inscription ----------

@bp.route("/inscription", methods=["GET", "POST"])
def inscription():
    if g.get("client"):
        return redirect(url_for("accueil"))
    form = {}
    if request.method == "POST":
        form = request.form.to_dict()
        try:
            maxi = int(os.environ.get("INSCRIPTIONS_PAR_HEURE", "5"))
            recentes = db.un("SELECT COUNT(*) AS n FROM journal_connexions WHERE evenement = 'inscription' "
                             "AND adresse_ip = %s AND date_evt > NOW() - INTERVAL 1 HOUR", (_ip(),))["n"]
            if maxi and recentes >= maxi:
                raise ErreurMetier("Trop d'inscriptions depuis cette adresse. Réessayez dans une heure.")
            cid = creer_client(form)
        except ErreurMetier as e:
            _signaler(e)
            form.pop("mot_de_passe", None)
            form.pop("confirmation", None)
            return render_template("auth/inscription.html", form=form, mdp_min=MDP_MIN), 400
        c = get_client(cid)
        journaliser(cid, "inscription")
        _ouvrir_session(c, "inscription")
        envoyer_code_courriel(c)
        session["bienvenue"] = True
        return redirect(url_for("accueil"))
    return render_template("auth/inscription.html", form=form, mdp_min=MDP_MIN)


# ---------- Vérification du courriel ----------
# MiniBanque n'envoie pas de vrais courriels : la « boîte aux lettres » est le journal de l'application
# (kubectl logs ...). Avec AFFICHER_CODE_COURRIEL=1, le code est aussi affiché à l'écran (démonstration).

def envoyer_code_courriel(c):
    code = f"{secrets.randbelow(10 ** 6):06d}"
    db.ecrire("UPDATE clients SET code_courriel = %s, code_courriel_exp = NOW() + INTERVAL %s MINUTE, "
              "code_courriel_essais = 0 WHERE id = %s", (generate_password_hash(code), CODE_COURRIEL_MINUTES, c["id"]))
    current_app.logger.warning("[COURRIEL SIMULÉ] À %s : code de vérification %s (valide %s min)",
                               c["courriel"], code, CODE_COURRIEL_MINUTES)
    if os.environ.get("AFFICHER_CODE_COURRIEL", "0") == "1":
        flash(f"Courriel simulé : votre code de vérification est {code}.", "succes")
    return code


@bp.route("/parametres/courriel", methods=["GET", "POST"])
def courriel():
    c = g.client
    if c["courriel_verifie"]:
        return redirect(url_for("parametres") + "#coordonnees")
    if request.method == "POST":
        if request.form.get("action") == "renvoyer":
            if c["code_actif"] and c["code_reste"] > CODE_COURRIEL_MINUTES * 60 - 60:
                flash("Un code vient d'être envoyé : attendez une minute avant d'en demander un autre.", "erreur")
            else:
                envoyer_code_courriel(c)
                flash(f"Un nouveau code est envoyé à {c['courriel']}.", "succes")
            return redirect(url_for("auth.courriel"))
        code = re.sub(r"\s", "", request.form.get("code", ""))
        valide = bool(c["code_courriel"] and c["code_actif"] and c["code_courriel_essais"] < CODE_COURRIEL_ESSAIS)
        if valide and check_password_hash(c["code_courriel"], code):
            db.ecrire("UPDATE clients SET courriel_verifie = 1, code_courriel = NULL, code_courriel_exp = NULL WHERE id = %s",
                      (c["id"],))
            journaliser(c["id"], "courriel_verifie")
            flash("Courriel vérifié : vous pouvez maintenant recevoir des virements Interac.", "succes")
            return redirect(url_for("parametres") + "#coordonnees")
        if valide:
            db.ecrire("UPDATE clients SET code_courriel_essais = code_courriel_essais + 1 WHERE id = %s", (c["id"],))
            _signaler(ErreurMetier("Ce code ne correspond pas. Vérifiez-le et réessayez.", "code"))
        else:
            _signaler(ErreurMetier("Ce code a expiré ou a été essayé trop de fois : demandez-en un nouveau.", "code"))
    return render_template("auth/courriel.html", page="parametres", c=c)


# ---------- Connexion ----------

@bp.route("/connexion", methods=["GET", "POST"])
def connexion():
    if g.get("client"):
        return redirect(url_for("accueil"))
    identifiant = ""
    if request.method == "POST":
        identifiant = (request.form.get("identifiant") or "").strip()
        mdp = request.form.get("mot_de_passe", "")
        chiffres = re.sub(r"[\s-]", "", identifiant)
        if re.fullmatch(r"\d{16}", chiffres):
            c = db.un("SELECT id FROM clients WHERE numero_carte = %s", (chiffres,))
        else:
            c = db.un("SELECT id FROM clients WHERE courriel = %s", (identifiant.lower(),))
        c = get_client(c["id"]) if c else None
        if c is None:
            check_password_hash(_HACHE_FACTICE, mdp)
            flash("Courriel, numéro de carte ou mot de passe incorrect.", "erreur")
        elif c["verrouille"]:
            check_password_hash(_HACHE_FACTICE, mdp)
            flash(f"Trop d'essais. Par sécurité, l'accès est bloqué pendant {VERROU_MINUTES} minutes au plus depuis cette adresse.", "erreur")
        elif not check_password_hash(c["mot_de_passe"], mdp):
            flash("Courriel, numéro de carte ou mot de passe incorrect.", "erreur")
            avis = _echec(c, "mot_de_passe_incorrect")
            if avis:
                flash(avis, "erreur")
        elif c["double_facteur"] and c["totp_secret"]:
            suite = session.get("suite")
            session.clear()
            session["suite"] = suite
            session["etape2"] = {"uid": c["id"], "t": int(time.time())}
            return redirect(url_for("auth.verification"))
        else:
            return redirect(_ouvrir_session(c, "mot de passe"))
        return render_template("auth/connexion.html", identifiant=identifiant), 401
    return render_template("auth/connexion.html", identifiant=identifiant)


@bp.post("/connexion/annuler")
def annuler():
    session.pop("etape2", None)
    return redirect(url_for("auth.connexion"))


@bp.post("/deconnexion")
def deconnexion():
    if g.get("client"):
        journaliser(g.client["id"], "deconnexion")
    session.clear()
    flash("Vous êtes déconnecté. Merci d'avoir utilisé MiniBanque.", "succes")
    return redirect(url_for("auth.connexion"))


# ---------- Validation en deux étapes (facultative) ----------

@bp.get("/connexion/verification")
def verification():
    c = _etape2()
    if c is None:
        flash("Recommencez la connexion : le délai de vérification est dépassé.", "erreur")
        return redirect(url_for("auth.connexion"))
    return render_template("auth/verification.html", c=c, nb_cles=len(cles_de(c["id"])))


def _pas_totp_valide(secret, code, dernier_pas):
    code = re.sub(r"\s", "", code or "")
    if not re.fullmatch(r"\d{6}", code):
        return None
    totp = pyotp.TOTP(secret)
    maintenant = int(time.time())
    pas_actuel = maintenant // totp.interval
    for decalage in (-1, 0, 1):
        if hmac.compare_digest(totp.at(maintenant, counter_offset=decalage), code):
            pas = pas_actuel + decalage
            return pas if pas > dernier_pas else None
    return None


@bp.post("/connexion/verification")
def verifier_code():
    c = _etape2()
    if c is None:
        flash("Recommencez la connexion : le délai de vérification est dépassé.", "erreur")
        return redirect(url_for("auth.connexion"))
    secret = dechiffrer(c["totp_secret"] or "")
    pas = _pas_totp_valide(secret, request.form.get("code"), c["totp_dernier_pas"]) if secret else None
    if pas is None:
        flash("Code incorrect ou déjà utilisé. Saisissez le code affiché maintenant dans votre application.", "erreur")
        avis = _echec(c, "code_incorrect")
        if avis:
            flash(avis, "erreur")
        if get_client(c["id"])["verrouille"]:
            session.pop("etape2", None)
            return redirect(url_for("auth.connexion"))
        return redirect(url_for("auth.verification"))
    db.ecrire("UPDATE clients SET totp_dernier_pas = %s WHERE id = %s", (pas, c["id"]))
    return redirect(_ouvrir_session(c, "mot de passe + code d'application"))


def _qr_svg(uri):
    image = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    svg = image.to_string(encoding="unicode")
    return Markup(re.sub(r"<\?xml[^>]*\?>", "", svg).replace("<svg ", '<svg role="img" aria-label="Code QR à scanner" ', 1))


@bp.route("/parametres/deux-etapes", methods=["GET", "POST"])
def activer_deux_etapes():
    c = g.client
    if c["double_facteur"]:
        return redirect(url_for("parametres") + "#securite")
    secret = dechiffrer(c["totp_attente"]) if c["totp_attente"] else None
    if secret is None:
        secret = pyotp.random_base32()
        db.ecrire("UPDATE clients SET totp_attente = %s WHERE id = %s", (chiffrer(secret), c["id"]))
    if request.method == "POST":
        pas = _pas_totp_valide(secret, request.form.get("code"), 0)
        if pas is None:
            _signaler(ErreurMetier("Ce code ne correspond pas. Vérifiez que l'heure du téléphone est automatique, "
                                   "puis saisissez le nouveau code.", "code"))
        else:
            db.ecrire("UPDATE clients SET totp_secret = totp_attente, totp_attente = NULL, totp_dernier_pas = %s, "
                      "double_facteur = 1 WHERE id = %s", (pas, c["id"]))
            journaliser(c["id"], "deux_etapes_activee")
            flash("Validation en deux étapes activée : un code vous sera demandé après le mot de passe.", "succes")
            return redirect(url_for("parametres") + "#securite")
    uri = pyotp.TOTP(secret).provisioning_uri(name=c["courriel"], issuer_name="MiniBanque")
    return render_template("auth/deux_etapes.html", page="parametres", qr=_qr_svg(uri),
                           secret_groupes=" ".join(secret[i:i + 4] for i in range(0, len(secret), 4)))


@bp.post("/parametres/deux-etapes/desactiver")
def desactiver_deux_etapes():
    c = g.client
    if not check_password_hash(c["mot_de_passe"], request.form.get("mot_de_passe", "")):
        _signaler(ErreurMetier("Mot de passe incorrect : la validation en deux étapes reste activée.", "mdp_desactiver"))
    else:
        db.ecrire("UPDATE clients SET double_facteur = 0, totp_secret = NULL, totp_attente = NULL WHERE id = %s", (c["id"],))
        journaliser(c["id"], "deux_etapes_desactivee")
        flash("Validation en deux étapes désactivée : seul le mot de passe sera demandé.", "succes")
    return redirect(url_for("parametres") + "#securite")


@bp.post("/parametres/mot-de-passe")
def changer_mot_de_passe():
    c = g.client
    actuel, nouveau = request.form.get("actuel", ""), request.form.get("nouveau", "")
    try:
        if not check_password_hash(c["mot_de_passe"], actuel):
            raise ErreurMetier("Le mot de passe actuel est incorrect.", "actuel")
        valider_mot_de_passe(nouveau, c["courriel"], "nouveau")
        if nouveau != request.form.get("confirmation", ""):
            raise ErreurMetier("La confirmation ne correspond pas au nouveau mot de passe.", "confirmation")
    except ErreurMetier as e:
        _signaler(e)
        return redirect(url_for("parametres") + "#mot-de-passe")
    jeton = secrets.token_hex(16)
    db.ecrire("UPDATE clients SET mot_de_passe = %s, jeton_session = %s WHERE id = %s",
              (generate_password_hash(nouveau), jeton, c["id"]))
    session["jeton"] = jeton
    journaliser(c["id"], "mot_de_passe_modifie")
    flash("Mot de passe modifié. Vos autres appareils connectés ont été déconnectés.", "succes")
    return redirect(url_for("parametres") + "#securite")


# ---------- Face ID / empreinte (clés d'accès WebAuthn) ----------

def _rp():
    rp_id = os.environ.get("WEBAUTHN_RP_ID") or request.host.split(":")[0]
    origine = os.environ.get("WEBAUTHN_ORIGIN") or request.host_url.rstrip("/")
    return rp_id, origine


def _b64(octets):
    return base64.urlsafe_b64encode(octets).rstrip(b"=").decode()


def _de_b64(texte):
    texte = texte or ""
    return base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4))


@bp.post("/connexion/cle/options")
def cle_connexion_options():
    """Connexion directe par Face ID (sans mot de passe), ou 2e étape si la validation en deux étapes est active."""
    rp_id, _ = _rp()
    c = _etape2()
    autorisees = [PublicKeyCredentialDescriptor(id=k["credential_id"]) for k in cles_de(c["id"])] if c else None
    options = generate_authentication_options(rp_id=rp_id, allow_credentials=autorisees,
                                              user_verification=UserVerificationRequirement.REQUIRED)
    session["defi_connexion"] = _b64(options.challenge)
    return current_app.response_class(options_to_json(options), mimetype="application/json")


@bp.post("/connexion/cle/verifier")
def cle_connexion_verifier():
    defi = session.pop("defi_connexion", None)
    donnees = request.get_json(silent=True) or {}
    if defi is None:
        return jsonify(erreur="Le délai est dépassé. Réessayez."), 400
    try:
        cle = db.un("SELECT * FROM cles_acces_clients WHERE credential_id = %s", (_de_b64(donnees.get("rawId", "")),))
    except ValueError:
        cle = None
    attendu = _etape2()
    if cle is None or (attendu and cle["client_id"] != attendu["id"]):
        return jsonify(erreur="Cet appareil n'est associé à aucun accès MiniBanque. Connectez-vous avec votre mot de passe, "
                              "puis ajoutez Face ID dans Paramètres."), 400
    c = get_client(cle["client_id"])
    if c["verrouille"]:
        return jsonify(erreur=f"Accès bloqué pendant {VERROU_MINUTES} minutes après plusieurs erreurs."), 400
    rp_id, origine = _rp()
    try:
        resultat = verify_authentication_response(
            credential=donnees, expected_challenge=_de_b64(defi), expected_rp_id=rp_id, expected_origin=origine,
            credential_public_key=cle["cle_publique"], credential_current_sign_count=cle["compteur"],
            require_user_verification=True)
    except Exception as e:
        current_app.logger.warning("Échec WebAuthn (connexion) : %s", e)
        avis = _echec(c, "face_id_refuse")
        return jsonify(erreur=" ".join(filter(None, ["La vérification Face ID ou empreinte a échoué.", avis]))), 400
    db.ecrire("UPDATE cles_acces_clients SET compteur = %s, derniere_utilisation = NOW() WHERE id = %s",
              (resultat.new_sign_count, cle["id"]))
    return jsonify(suite=_ouvrir_session(c, f"Face ID ou empreinte ({cle['nom']})"))


@bp.post("/parametres/cle/options")
def cle_ajout_options():
    c = g.client
    rp_id, _ = _rp()
    options = generate_registration_options(
        rp_id=rp_id, rp_name="MiniBanque", user_id=f"minibanque-client-{c['id']}".encode(),
        user_name=c["courriel"], user_display_name=f"{c['prenom']} {c['nom']}",
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=k["credential_id"]) for k in cles_de(c["id"])],
    )
    session["defi_ajout"] = _b64(options.challenge)
    return current_app.response_class(options_to_json(options), mimetype="application/json")


@bp.post("/parametres/cle/enregistrer")
def cle_ajout_enregistrer():
    c = g.client
    defi = session.pop("defi_ajout", None)
    donnees = request.get_json(silent=True) or {}
    nom = re.sub(r"\s+", " ", str(donnees.pop("nom", "") or "")).strip()[:60] or "Cet appareil"
    if defi is None:
        return jsonify(erreur="Demande expirée. Recommencez."), 400
    rp_id, origine = _rp()
    try:
        r = verify_registration_response(credential=donnees, expected_challenge=_de_b64(defi), expected_rp_id=rp_id,
                                         expected_origin=origine, require_user_verification=True)
        db.ecrire("INSERT INTO cles_acces_clients (client_id, credential_id, cle_publique, compteur, nom) "
                  "VALUES (%s, %s, %s, %s, %s)", (c["id"], r.credential_id, r.credential_public_key, r.sign_count, nom))
    except pymysql.err.IntegrityError:
        return jsonify(erreur="Cet appareil est déjà enregistré."), 400
    except Exception as e:
        current_app.logger.warning("Échec WebAuthn (ajout) : %s", e)
        return jsonify(erreur="L'appareil n'a pas pu être enregistré. Réessayez."), 400
    journaliser(c["id"], "face_id_ajoute", nom)
    flash(f"« {nom} » est prêt : à la prochaine connexion, touchez « Se connecter avec Face ID ».", "succes")
    return jsonify(suite=url_for("parametres", ajout=1) + "#securite")


@bp.post("/parametres/cle/<int:cle_id>/supprimer")
def cle_supprimer(cle_id):
    c = g.client
    cle = db.un("SELECT * FROM cles_acces_clients WHERE id = %s AND client_id = %s", (cle_id, c["id"]))
    if cle and db.ecrire("DELETE FROM cles_acces_clients WHERE id = %s", (cle_id,)):
        journaliser(c["id"], "face_id_retire", cle["nom"])
        flash(f"« {cle['nom']} » ne peut plus servir à vous connecter.", "succes")
    return redirect(url_for("parametres") + "#securite")


# ---------- Commandes de soutien (kubectl exec ... -- flask --app app ...) ----------

def _demander_mdp(courriel):
    while True:
        mdp = click.prompt("Nouveau mot de passe", hide_input=True, confirmation_prompt="Confirmer le mot de passe")
        try:
            valider_mot_de_passe(mdp, courriel)
            return mdp
        except ErreurMetier as e:
            click.echo(str(e))


def _client_cli(courriel):
    db.assurer_schema()
    c = db.un("SELECT * FROM clients WHERE courriel = %s", ((courriel or "").strip().lower(),))
    if c is None:
        raise click.ClickException("Aucun client avec ce courriel.")
    return c


@bp.cli.command("changer-mot-de-passe")
@click.argument("courriel")
def changer_mdp_cli(courriel):
    """Mot de passe oublié : en définit un nouveau et débloque l'accès."""
    c = _client_cli(courriel)
    db.ecrire("DELETE FROM tentatives_connexion WHERE client_id = %s", (c["id"],))
    db.ecrire("UPDATE clients SET mot_de_passe = %s, echecs = 0, verrou_jusqua = NULL, jeton_session = %s WHERE id = %s",
              (generate_password_hash(_demander_mdp(c["courriel"])), secrets.token_hex(16), c["id"]))
    click.echo("Mot de passe changé et accès débloqué.")


@bp.cli.command("reinitialiser-securite")
@click.argument("courriel")
def reinitialiser_cli(courriel):
    """Téléphone perdu : retire la validation en deux étapes et Face ID, et débloque l'accès."""
    c = _client_cli(courriel)
    db.ecrire("DELETE FROM cles_acces_clients WHERE client_id = %s", (c["id"],))
    db.ecrire("DELETE FROM tentatives_connexion WHERE client_id = %s", (c["id"],))
    db.ecrire("UPDATE clients SET double_facteur = 0, totp_secret = NULL, totp_attente = NULL, echecs = 0, "
              "verrou_jusqua = NULL, jeton_session = %s WHERE id = %s", (secrets.token_hex(16), c["id"]))
    click.echo("Validation en deux étapes et Face ID retirés ; accès débloqué.")
