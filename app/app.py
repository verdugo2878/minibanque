"""MiniBanque : banque en ligne (frontend Flask), niveau 1 de l'application à deux niveaux.

Configuration par variables d'environnement :
DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, SECRET_KEY, APP_VERSION,
facultatives : DEMO_COURRIEL, DEMO_MOT_DE_PASSE, BONUS_BIENVENUE, COOKIE_SECURISE,
SESSION_INACTIVITE_MINUTES, WEBAUTHN_RP_ID, WEBAUTHN_ORIGIN, PROXIES_DE_CONFIANCE, AFFICHER_CODE_COURRIEL,
INSCRIPTIONS_PAR_HEURE, MINIBANQUE_DEV (1 = développement : clé secrète par défaut et mode debug permis).

Toutes les pages demandent une connexion, sauf l'inscription, la connexion, /health et /ready.
Chaque opération d'argent suit trois étapes : saisie, vérification, confirmation (reçu).
"""
import csv
import io
import os
import re
import secrets
import socket
from datetime import date, timedelta
from decimal import Decimal

import pymysql
from flask import (Flask, Response, abort, flash, g, get_flashed_messages, jsonify, redirect, render_template,
                   request, session, url_for)
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

import auth
import banque
import db
from db import ErreurMetier

app = Flask(__name__)
DEV = os.environ.get("MINIBANQUE_DEV", "0") == "1"
app.secret_key = os.environ.get("SECRET_KEY") or ("dev-uniquement-a-changer" if DEV else None)
if not app.secret_key:
    # Sans clé secrète, n'importe qui pourrait fabriquer une session : on refuse de démarrer.
    raise RuntimeError("SECRET_KEY est obligatoire (python -c \"import secrets; print(secrets.token_hex(32))\"). "
                       "Pour un essai local seulement : MINIBANQUE_DEV=1.")
# Derrière un Ingress ou un répartiteur : nombre de proxys de confiance (0 = aucun). Sert à lire la vraie
# adresse IP du client (journal, blocage par IP). Ne jamais le régler au-delà du nombre réel de proxys.
_proxys = int(os.environ.get("PROXIES_DE_CONFIANCE", "0"))
if _proxys:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_proxys, x_proto=_proxys, x_host=_proxys)
app.config.update(
    SESSION_COOKIE_NAME="minibanque_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURISE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=10),
    WTF_CSRF_TIME_LIMIT=None,
    MAX_CONTENT_LENGTH=25 * 1024 * 1024,          # deux photos de chèque
)
app.teardown_appcontext(db.close_db)
csrf = CSRFProtect(app)
app.register_blueprint(auth.bp)
app.before_request(auth.garde)

POD = socket.gethostname()
VERSION = os.environ.get("APP_VERSION", "dev")
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
STATUTS_INTERAC = {"EN_ATTENTE": "En attente", "DEPOSE": "Déposé", "ANNULE": "Annulé", "REFUSE": "Refusé", "EXPIRE": "Expiré"}
STATUTS_FACTURE = {"EFFECTUE": "Effectué", "PREVU": "Prévu", "ANNULE": "Annulé", "ECHOUE": "Échoué : fonds insuffisants"}


# ---------- Sécurité HTTP ----------

@app.after_request
def entetes_securite(reponse):
    reponse.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    reponse.headers.setdefault("X-Frame-Options", "DENY")
    reponse.headers.setdefault("X-Content-Type-Options", "nosniff")
    reponse.headers.setdefault("Referrer-Policy", "same-origin")
    reponse.headers.setdefault("Permissions-Policy", "publickey-credentials-get=(self), publickey-credentials-create=(self), "
                                                     "camera=(self), microphone=(), geolocation=()")
    if request.endpoint != "static":
        reponse.headers["Cache-Control"] = "no-store"
    return reponse


@app.errorhandler(CSRFError)
def jeton_invalide(_e):
    message = "La page a expiré pour votre sécurité. Recommencez l'opération."
    if request.is_json:
        return jsonify(erreur=message), 400
    flash(message, "erreur")
    return redirect(url_for("accueil"))


@app.errorhandler(404)
def introuvable(_e):
    return render_template("erreur.html", page=None, titre="Page introuvable",
                           message="Cette page ou ce compte n'existe pas."), 404


@app.errorhandler(413)
def trop_gros(_e):
    flash("Les photos sont trop lourdes (25 Mo au total au maximum).", "erreur")
    return redirect(url_for("cheques"))


@app.errorhandler(pymysql.MySQLError)
def base_indisponible(_e):
    return render_template("erreur.html", page=None, titre="Service momentanément indisponible",
                           message="La base de données ne répond pas. Réessayez dans quelques secondes."), 503


# ---------- Filtres et contexte ----------

app.template_filter("argent")(banque.argent)
app.template_filter("masque")(banque.masque)
app.template_filter("libelle")(banque.libelle)


@app.template_filter("date_courte")
def date_courte(d):
    return d.strftime("%d/%m/%Y") if d else ""


@app.template_filter("date_longue")
def date_longue(d):
    return f"{d.day} {MOIS[d.month - 1]} {d.year}" if d else ""


@app.template_filter("jour_mois")
def jour_mois(d):
    return f"{d.day} {MOIS_COURTS[d.month - 1]}" if d else ""


@app.template_filter("heure")
def heure(d):
    return d.strftime("%H:%M") if d else ""


@app.template_filter("numero_carte")
def numero_carte(n):
    return " ".join(n[i:i + 4] for i in range(0, len(n or ""), 4))


@app.template_filter("initiales")
def initiales(c):
    return ((c.get("prenom") or "?")[:1] + (c.get("nom") or "")[:1]).upper()


def erreur_de(champ):
    messages = get_flashed_messages(with_categories=True)
    if champ in [m for cat, m in messages if cat == "champ"]:
        return next((m for cat, m in messages if cat == "erreur"), None)
    return None


@app.context_processor
def contexte_global():
    auj = date.today()
    c = g.get("client")
    a_deposer = 0
    if c:
        try:
            a_deposer = len(banque.interac_a_deposer(c))
        except pymysql.MySQLError:
            pass
    return {"pod": POD, "version": VERSION, "client": c, "erreur_de": erreur_de, "produits": banque.PRODUITS,
            "aujourdhui": f"{JOURS[auj.weekday()]} {auj.day} {MOIS[auj.month - 1]}", "nb_a_deposer": a_deposer,
            "statuts_interac": STATUTS_INTERAC, "statuts_facture": STATUTS_FACTURE, "date_jour": auj.isoformat()}


def signaler(e):
    flash(str(e), "erreur")
    if getattr(e, "champ", None):
        flash(e.champ, "champ")


def _signe(m):
    return ("−" if m["sens"] == "D" else "+") + banque.argent(m["montant"])


app.jinja_env.globals["signe"] = _signe


# ---------- Sondes Kubernetes ----------

@app.get("/health")
def health():
    return {"status": "ok", "pod": POD}, 200


@app.get("/ready")
def ready():
    ok = db.ping()
    return {"status": "ready" if ok else "db-unavailable"}, (200 if ok else 503)


# ---------- Opérations en trois étapes : saisie, vérification, reçu ----------

def operation(nom, gabarit, preparer, executer, resume, contexte, fichiers=False):
    """Saisie -> vérification (rien n'est encore fait) -> confirmation (opération et reçu)."""
    if request.method == "POST":
        etape = request.form.get("etape", "verifier")
        attente = session.get("attente")
        if etape in ("confirmer", "modifier"):
            if not attente or attente.get("nom") != nom or attente.get("jeton") != request.form.get("jeton"):
                flash("Cette opération a expiré. Recommencez-la.", "erreur")
                return redirect(request.path)
            if etape == "modifier":
                return render_template(gabarit, form=attente["form"], **contexte())
            # Le jeton est consommé en base AVANT d'agir : deux envois simultanés (double clic, rejeu du même
            # cookie de session) ne peuvent pas exécuter l'opération deux fois.
            try:
                db.ecrire("INSERT INTO jetons_operation (jeton, client_id) VALUES (%s, %s)", (attente["jeton"], g.client["id"]))
            except pymysql.err.IntegrityError:
                flash("Cette opération a déjà été envoyée : vérifiez vos comptes avant de la refaire.", "erreur")
                return redirect(url_for("accueil"))
            try:
                recu = executer(g.client, attente["form"])
            except ErreurMetier as e:
                db.ecrire("DELETE FROM jetons_operation WHERE jeton = %s", (attente["jeton"],))   # refus : on peut corriger
                signaler(e)
                return render_template(gabarit, form=attente["form"], **contexte()), 400
            except Exception:
                db.ecrire("DELETE FROM jetons_operation WHERE jeton = %s", (attente["jeton"],))
                raise
            session.pop("attente", None)
            session["recu"] = recu
            return redirect(url_for("recu"))
        form = {k: v for k, v in request.form.items() if k not in ("csrf_token", "etape", "jeton")}
        try:
            p = preparer(g.client, form, request.files) if fichiers else preparer(g.client, form)
        except ErreurMetier as e:
            signaler(e)
            return render_template(gabarit, form=form, **contexte()), 400
        jeton = secrets.token_hex(8)      # 16 caractères
        session["attente"] = {"nom": nom, "form": form, "jeton": jeton}
        titre, lignes, note = resume(p)
        return render_template("verifier.html", titre=titre, lignes=lignes, note=note, jeton=jeton,
                               page=contexte().get("page"), retour=request.path)
    form = {k: v for k, v in request.args.items()}
    return render_template(gabarit, form=form, **contexte())


@app.get("/recu")
def recu():
    r = session.pop("recu", None)
    if not r:
        return redirect(url_for("accueil"))
    return render_template("recu.html", r=r, page=None)


# ---------- Accueil et comptes ----------

@app.get("/")
def accueil():
    c = g.client
    banque.traiter_echeances(c["id"])
    banque.expirer_interac()
    banque.mettre_a_jour_interets(c["id"])
    s = banque.synthese(c["id"])
    prevus = [p for p in banque.paiements(c["id"]) if p["statut"] == "PREVU"][:3]
    return render_template("accueil.html", page="comptes", s=s, recents=banque.mouvements_recents(c["id"], 6),
                           a_deposer=banque.interac_a_deposer(c), prevus=prevus, bienvenue=session.pop("bienvenue", False))


@app.get("/comptes/<int:compte_id>")
def detail_compte(compte_id):
    c = banque.compte(g.client["id"], compte_id)
    if c is None:
        abort(404)
    banque.mettre_a_jour_interets(g.client["id"])
    c = banque.compte(g.client["id"], compte_id)
    f = {k: request.args.get(k, "").strip() for k in ("q", "du", "au", "sens")}
    try:
        du = date.fromisoformat(f["du"]) if f["du"] else None
        au = date.fromisoformat(f["au"]) if f["au"] else None
    except ValueError:
        du = au = None
    ops = banque.rechercher(g.client["id"], q=f["q"][:60], compte_id=c["id"], du=du, au=au, sens=f["sens"] or None, limite=300)
    if request.args.get("format") == "csv":
        return _csv(ops, f"releve-{c['numero']}.csv")
    return render_template("compte.html", page="comptes", c=c, ops=ops, f=f, filtre=any(f.values()),
                           carte=banque.infos_carte(c) if c["type"] == "CREDIT" else None,
                           marchands=banque.MARCHANDS, fermer=request.args.get("fermer") == "1",
                           autres=[a for a in banque.comptes(g.client["id"]) if a["id"] != c["id"]])


def _cellule_csv(texte):
    """Évite l'injection de formule dans Excel : une cellule ne doit pas commencer par = + - @."""
    texte = str(texte or "")
    return "'" + texte if texte[:1] in ("=", "+", "-", "@", "\t", "\r") else texte


def _csv(ops, nom):
    sortie = io.StringIO()
    w = csv.writer(sortie, delimiter=";")
    w.writerow(["Date", "Compte", "Description", "Référence", "Débit", "Crédit", "Solde après"])
    for m in ops:
        montant = f"{m['montant']:.2f}".replace(".", ",")
        w.writerow([m["date_op"].strftime("%Y-%m-%d %H:%M"), m["numero"], _cellule_csv(m["description"]), m["reference"],
                    montant if m["sens"] == "D" else "", montant if m["sens"] == "C" else "",
                    f"{m['solde_apres']:.2f}".replace(".", ",")])
    return Response("\ufeff" + sortie.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{nom}"'})


@app.post("/comptes/<int:compte_id>/renommer")
def renommer(compte_id):
    try:
        banque.renommer_compte(g.client, compte_id, request.form.get("surnom"))
        flash("Surnom enregistré.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("detail_compte", compte_id=compte_id))


@app.post("/comptes/<int:compte_id>/fermer")
def fermer(compte_id):
    try:
        c = banque.fermer_compte(g.client, compte_id)
        flash(f"{banque.libelle(c)} est fermé.", "succes")
        return redirect(url_for("accueil"))
    except ErreurMetier as e:
        signaler(e)
        return redirect(url_for("detail_compte", compte_id=compte_id))


@app.post("/comptes/<int:compte_id>/verrou")
def verrou_carte(compte_id):
    try:
        verrouillee = banque.basculer_verrou_carte(g.client, compte_id)
        flash("Carte verrouillée : les achats sont refusés jusqu'au déverrouillage." if verrouillee
              else "Carte déverrouillée : vous pouvez de nouveau l'utiliser.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("detail_compte", compte_id=compte_id))


@app.post("/comptes/<int:compte_id>/achat")
def achat(compte_id):
    try:
        m = banque.achat_demo(g.client, compte_id, request.form.get("marchand"), request.form.get("montant"))
        flash(f"Achat de {banque.argent(m)} chez {request.form.get('marchand')} autorisé.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("detail_compte", compte_id=compte_id) + "#outils")


@app.post("/comptes/<int:compte_id>/retrait")
def retrait(compte_id):
    try:
        m = banque.retrait_demo(g.client, compte_id, request.form.get("montant"))
        flash(f"Retrait de {banque.argent(m)} effectué au guichet automatique.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("detail_compte", compte_id=compte_id) + "#outils")


@app.route("/ouvrir", methods=["GET", "POST"])
def ouvrir():
    form = request.form.to_dict() if request.method == "POST" else {"type": request.args.get("type", "")}
    if request.method == "POST":
        try:
            cid = banque.ouvrir_compte(g.client, form)
            c = banque.compte(g.client["id"], cid)
            session["recu"] = {"titre": "Produit ouvert", "reference": c["numero"], "lignes": [
                ("Produit", c["produit"]), ("Numéro", banque.masque(c["numero"]) if c["type"] == "CREDIT" else c["numero"]),
                ("Solde", banque.argent(c["solde"])) if c["type"] != "CREDIT" else ("Limite de crédit", banque.argent(c["limite_credit"]))],
                "note": "Votre carte arrivera par la poste d'ici 7 à 10 jours ouvrables. Vous pouvez déjà l'utiliser en ligne."
                if c["type"] == "CREDIT" else "Le compte est prêt : vous pouvez y virer de l'argent dès maintenant.",
                "lien": url_for("detail_compte", compte_id=cid), "lien_texte": "Voir le compte"}
            return redirect(url_for("recu"))
        except ErreurMetier as e:
            signaler(e)
    return render_template("ouvrir.html", page="ouvrir", form=form, limites=banque.LIMITES_CREDIT,
                           comptes=banque.comptes(g.client["id"]), max_comptes=banque.MAX_COMPTES)


# ---------- Virements entre mes comptes ----------

def _ctx_virement():
    return {"page": "virements", "comptes": banque.comptes(g.client["id"])}


def _resume_virement(p):
    carte = p["destination"]["type"] == "CREDIT"
    return ("Paiement de carte de crédit" if carte else "Virement entre vos comptes",
            [("De", banque.libelle(p["source"])), ("Vers", banque.libelle(p["destination"])),
             ("Montant", banque.argent(p["montant"])), ("Date", "Aujourd'hui")], None)


@app.route("/virements", methods=["GET", "POST"])
def virements():
    return operation("virement", "virements.html", banque.preparer_virement, banque.executer_virement,
                     _resume_virement, _ctx_virement)


# ---------- Interac ----------

def _ctx_interac():
    c = g.client
    return {"page": "virements", "comptes": [x for x in banque.comptes(c["id"]) if x["type"] != "CREDIT"],
            "contacts": banque.contacts(c["id"]), "reste": max(banque.INTERAC_PAR_JOUR - banque.envoye_24h(c["id"]), 0),
            "maximum": banque.INTERAC_MAX}


def _resume_interac(p):
    lignes = [("De", banque.libelle(p["source"])), ("À", f"{p['contact']['nom']} ({p['contact']['courriel']})"),
              ("Montant", banque.argent(p["montant"])), ("Frais", "0,00 $")]
    if p["message"]:
        lignes.append(("Message", p["message"]))
    if p["autodepot"]:
        note = "Ce destinataire est inscrit au dépôt automatique : l'argent sera déposé dans son compte tout de suite, sans question de sécurité."
    else:
        lignes.append(("Question de sécurité", p["question"]))
        note = "L'argent quitte votre compte dès la confirmation. Vous pourrez annuler tant que le virement n'est pas déposé."
    return "Virement Interac", lignes, note


@app.route("/interac", methods=["GET", "POST"])
def interac():
    banque.expirer_interac()
    return operation("interac", "interac.html", banque.preparer_interac, banque.executer_interac,
                     _resume_interac, _ctx_interac)


@app.route("/interac/destinataires", methods=["GET", "POST"])
def destinataires():
    form = {}
    if request.method == "POST":
        form = request.form.to_dict()
        try:
            contact = banque.ajouter_contact(g.client, form.get("nom"), form.get("courriel"))
            flash(f"{contact['nom']} est ajouté à vos destinataires Interac.", "succes")
            suite = request.form.get("suite")
            return redirect(url_for("interac", contact=contact["id"]) if suite == "envoyer" else url_for("destinataires"))
        except ErreurMetier as e:
            signaler(e)
    return render_template("destinataires.html", page="virements", form=form, contacts=banque.contacts(g.client["id"]))


@app.post("/interac/destinataires/<int:contact_id>/supprimer")
def supprimer_destinataire(contact_id):
    if banque.supprimer_contact(g.client, contact_id):
        flash("Destinataire retiré de votre liste.", "succes")
    return redirect(url_for("destinataires"))


@app.get("/interac/historique")
def historique_interac():
    banque.expirer_interac()
    envoyes, recus = banque.historique_interac(g.client)
    return render_template("interac_historique.html", page="virements", envoyes=envoyes, recus=recus,
                           a_deposer=banque.interac_a_deposer(g.client))


@app.route("/interac/envoyes/<int:vid>", methods=["GET", "POST"])
def interac_envoye(vid):
    v = banque.interac_envoye(g.client, vid)
    if v is None:
        abort(404)
    if request.method == "POST":
        try:
            banque.annuler_interac(g.client, vid)
            flash(f"Virement annulé : {banque.argent(v['montant'])} sont retournés dans votre compte.", "succes")
        except ErreurMetier as e:
            signaler(e)
        return redirect(url_for("interac_envoye", vid=vid))
    return render_template("interac_envoye.html", page="virements", v=v, annuler=request.args.get("annuler") == "1")


@app.route("/interac/recus/<int:vid>", methods=["GET", "POST"])
def interac_recu(vid):
    v = banque.interac_recu(g.client, vid)
    if v is None:
        abort(404)
    comptes = [x for x in banque.comptes(g.client["id"]) if x["type"] != "CREDIT"]
    if request.method == "POST":
        if request.form.get("action") == "refuser":
            try:
                banque.refuser_interac(g.client, vid)
                flash("Virement refusé : l'argent retourne à l'expéditeur.", "succes")
            except ErreurMetier as e:
                signaler(e)
            return redirect(url_for("historique_interac"))
        try:
            session["recu"] = banque.deposer_interac(g.client, vid, request.form.get("reponse"), request.form.get("compte"))
            return redirect(url_for("recu"))
        except ErreurMetier as e:
            signaler(e)
            v = banque.interac_recu(g.client, vid)
            if v["statut"] != "EN_ATTENTE":
                return redirect(url_for("historique_interac"))
    return render_template("interac_recu.html", page="virements", v=v, comptes=comptes)


# ---------- Factures ----------

def _ctx_factures():
    c = g.client
    return {"page": "factures", "comptes": banque.comptes(c["id"]), "beneficiaires": banque.beneficiaires(c["id"]),
            "date_max": (date.today() + timedelta(days=365)).isoformat()}


def _resume_facture(p):
    b = p["beneficiaire"]
    immediat = p["date"] == date.today()
    return ("Paiement de facture", [
        ("À", f"{b['nom']}{' (' + b['surnom'] + ')' if b['surnom'] else ''}"), ("Numéro de compte", b["numero_reference"]),
        ("De", banque.libelle(p["source"])), ("Montant", banque.argent(p["montant"])),
        ("Date", "Aujourd'hui" if immediat else p["date"].strftime("%d/%m/%Y"))],
        "Prévoyez 2 à 3 jours ouvrables pour que le fournisseur reçoive le paiement." if immediat
        else "Le paiement sera fait à la date prévue si les fonds sont suffisants ce jour-là.")


@app.route("/factures", methods=["GET", "POST"])
def factures():
    banque.traiter_echeances(g.client["id"])
    return operation("facture", "factures.html", banque.preparer_facture, banque.executer_facture,
                     _resume_facture, _ctx_factures)


@app.route("/factures/fournisseurs", methods=["GET", "POST"])
def fournisseurs():
    form = {}
    if request.method == "POST":
        form = request.form.to_dict()
        try:
            banque.ajouter_beneficiaire(g.client, form.get("fournisseur"), form.get("reference"), form.get("surnom"))
            flash(f"{banque.FOURNISSEURS[form['fournisseur']][0]} est ajouté à vos fournisseurs.", "succes")
            return redirect(url_for("factures") if form.get("suite") == "payer" else url_for("fournisseurs"))
        except ErreurMetier as e:
            signaler(e)
    return render_template("fournisseurs.html", page="factures", form=form, catalogue=banque.FOURNISSEURS,
                           beneficiaires=banque.beneficiaires(g.client["id"]))


@app.post("/factures/fournisseurs/<int:bid>/supprimer")
def supprimer_fournisseur(bid):
    try:
        banque.supprimer_beneficiaire(g.client, bid)
        flash("Fournisseur retiré de votre liste.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("fournisseurs"))


@app.get("/factures/historique")
def historique_factures():
    banque.traiter_echeances(g.client["id"])
    return render_template("factures_historique.html", page="factures", paiements=banque.paiements(g.client["id"]))


@app.post("/factures/<int:pid>/annuler")
def annuler_facture(pid):
    try:
        banque.annuler_paiement(g.client, pid)
        flash("Paiement prévu annulé.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("historique_factures"))


# ---------- Dépôt mobile de chèque ----------

def _ctx_cheques():
    c = g.client
    return {"page": "cheques", "comptes": [x for x in banque.comptes(c["id"]) if x["type"] != "CREDIT"],
            "depots": banque.depots_cheques(c["id"]), "maximum": banque.CHEQUE_MAX}


def _resume_cheque(p):
    return ("Dépôt de chèque", [("Dans", banque.libelle(p["compte"])), ("Montant", banque.argent(p["montant"])),
                                ("Émis par", p["emetteur"]), ("Numéro du chèque", p["numero"]),
                                ("Date du chèque", p["date_cheque"].strftime("%d/%m/%Y")), ("Photos", "Recto et verso reçues")],
            "Vérifiez que le montant correspond exactement au montant écrit sur le chèque.")


@app.route("/cheques", methods=["GET", "POST"])
def cheques():
    return operation("cheque", "cheques.html", banque.preparer_cheque, banque.executer_cheque,
                     _resume_cheque, _ctx_cheques, fichiers=True)


# ---------- Recherche ----------

@app.get("/recherche")
def recherche():
    c = g.client
    f = {k: request.args.get(k, "").strip() for k in ("q", "compte", "du", "au", "min", "max", "sens")}
    erreurs, crit = [], {}
    try:
        crit["du"] = date.fromisoformat(f["du"]) if f["du"] else None
        crit["au"] = date.fromisoformat(f["au"]) if f["au"] else None
    except ValueError:
        erreurs.append("Date invalide.")
    for cle, nom in (("min", "mini"), ("max", "maxi")):
        try:
            crit[nom] = Decimal(f[cle].replace(",", ".").replace(" ", "")) if f[cle] else None
        except Exception:
            erreurs.append("Montant invalide.")
    lance = any(f.values())
    ops = []
    if lance and not erreurs:
        ops = banque.rechercher(c["id"], q=f["q"][:60], compte_id=f["compte"] or None, sens=f["sens"] or None, **crit)
        if request.args.get("format") == "csv":
            return _csv(ops, "recherche-minibanque.csv")
    return render_template("recherche.html", page="recherche", f=f, ops=ops, lance=lance, erreurs=erreurs,
                           comptes=banque.comptes(c["id"], ouverts=False))


# ---------- Paramètres ----------

@app.get("/parametres")
def parametres():
    c = g.client
    journal = db.tous("SELECT * FROM journal_connexions WHERE client_id = %s ORDER BY date_evt DESC, id DESC LIMIT 8", (c["id"],))
    return render_template("parametres.html", page="parametres", cles=auth.cles_de(c["id"]), journal=journal,
                           comptes=[x for x in banque.comptes(c["id"]) if x["type"] != "CREDIT"],
                           inactivite=auth.INACTIVITE_MINUTES, mdp_min=auth.MDP_MIN)


@app.post("/parametres/coordonnees")
def coordonnees():
    tel = (request.form.get("telephone") or "").strip()
    if tel and not re.fullmatch(r"[0-9+()\-.\s]{10,20}", tel):
        signaler(ErreurMetier("Numéro de téléphone invalide, par exemple 418 555-0123.", "telephone"))
    else:
        db.ecrire("UPDATE clients SET telephone = %s WHERE id = %s", (tel, g.client["id"]))
        flash("Coordonnées enregistrées.", "succes")
    return redirect(url_for("parametres") + "#coordonnees")


@app.post("/parametres/autodepot")
def autodepot():
    try:
        c = banque.regler_autodepot(g.client, request.form.get("compte"))
        flash(f"Dépôt automatique activé : les virements Interac envoyés à {g.client['courriel']} iront dans {banque.libelle(c)}."
              if c else "Dépôt automatique désactivé : une question de sécurité sera demandée à vos expéditeurs.", "succes")
    except ErreurMetier as e:
        signaler(e)
    return redirect(url_for("parametres") + "#interac")


@app.post("/parametres/carte-client")
def carte_client():
    db.ecrire("UPDATE clients SET carte_verrouillee = NOT carte_verrouillee WHERE id = %s", (g.client["id"],))
    flash("Carte client verrouillée : les retraits au guichet sont refusés." if not g.client["carte_verrouillee"]
          else "Carte client déverrouillée.", "succes")
    return redirect(url_for("parametres") + "#carte")


@app.get("/plus")
def plus():
    return render_template("plus.html", page="plus")


@app.cli.command("traiter-taches")
def traiter_taches():
    """Tâches quotidiennes (CronJob) : paiements prévus, virements Interac expirés, intérêts du mois."""
    db.assurer_schema()
    banque.traiter_taches()
    print("Tâches terminées.")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=DEV)
