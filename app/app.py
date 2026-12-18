"""MiniBanque : frontend web (Flask), niveau 1 de l'application.

Configuration uniquement par variables d'environnement :
DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, SECRET_KEY, APP_VERSION,
ADMIN_IDENTIFIANT, ADMIN_MOT_DE_PASSE (premier agent), COOKIE_SECURISE, WEBAUTHN_RP_ID, WEBAUTHN_ORIGIN.

Toutes les pages exigent une connexion en deux étapes (voir auth.py), sauf /health et /ready.
"""
import os
import socket
import time
from datetime import date, timedelta
from decimal import Decimal

import pymysql
from flask import (Flask, abort, flash, g, get_flashed_messages, jsonify, redirect, render_template, request,
                   url_for)
from flask_wtf.csrf import CSRFError, CSRFProtect

import auth
import db

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-uniquement-a-changer")
app.config.update(
    SESSION_COOKIE_NAME="minibanque_session",
    SESSION_COOKIE_HTTPONLY=True,                 # cookie illisible par JavaScript
    SESSION_COOKIE_SAMESITE="Lax",                # pas envoyé par les formulaires d'autres sites
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURISE", "0") == "1",   # à 1 derrière HTTPS
    PERMANENT_SESSION_LIFETIME=timedelta(hours=10),   # au plus une journée de travail
    WTF_CSRF_TIME_LIMIT=None,                     # jeton valable tant que la session l'est
)
app.teardown_appcontext(db.close_db)
csrf = CSRFProtect(app)                           # jeton anti-CSRF sur tous les formulaires POST
app.register_blueprint(auth.bp)
app.before_request(auth.garde)


@app.after_request
def entetes_securite(reponse):
    """En-têtes de sécurité HTTP : pas d'iframe, pas de script externe, pas de cache des pages bancaires."""
    reponse.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    )
    reponse.headers.setdefault("X-Frame-Options", "DENY")
    reponse.headers.setdefault("X-Content-Type-Options", "nosniff")
    reponse.headers.setdefault("Referrer-Policy", "same-origin")
    reponse.headers.setdefault("Permissions-Policy",
                               "publickey-credentials-get=(self), publickey-credentials-create=(self), "
                               "camera=(), microphone=(), geolocation=()")
    if request.endpoint != "static":
        reponse.headers["Cache-Control"] = "no-store"
    return reponse


@app.errorhandler(CSRFError)
def jeton_invalide(_e):
    message = "La page a expiré pour votre sécurité. Recommencez l'opération."
    if request.is_json:
        return jsonify(erreur=message), 400
    flash(message, "erreur")
    destination = request.referrer if auth._suite_sure(urlsplit_path(request.referrer)) else url_for("vue_ensemble")
    return redirect(destination)


def urlsplit_path(url):
    """Chemin d'une URL du même site (pour revenir à la page précédente sans risque)."""
    from urllib.parse import urlsplit
    if not url:
        return None
    parties = urlsplit(url)
    return parties.path if parties.netloc == request.host else None

POD = socket.gethostname()
VERSION = os.environ.get("APP_VERSION", "dev")
JOURS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
        "août", "septembre", "octobre", "novembre", "décembre"]
JOURS_LONGS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
TYPES = {
    "DEPOT": ("Dépôt", True),
    "RETRAIT": ("Retrait", False),
    "VIREMENT_EMIS": ("Virement émis", False),
    "VIREMENT_RECU": ("Virement reçu", True),
}


# ---------- Filtres d'affichage ----------

@app.template_filter("argent")
def argent(valeur):
    """Decimal('12480') -> '12 480,00 $' (format québécois)."""
    texte = f"{Decimal(valeur or 0):,.2f}".replace(",", " ").replace(".", ",")
    return f"{texte}\xa0$"


@app.template_filter("compact")
def compact(valeur):
    """Graduation d'axe : 1500 -> '1,5 k$', 250 -> '250 $'."""
    v = float(valeur or 0)
    if v >= 1000:
        return f"{v / 1000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + "\xa0k$"
    return f"{v:.0f}\xa0$"


@app.template_filter("date_courte")
def date_courte(d):
    return d.strftime("%d/%m/%Y") if d else ""


@app.template_filter("date_heure")
def date_heure(d):
    return d.strftime("%d/%m · %H:%M") if d else ""


MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


@app.template_filter("jour_mois")
def jour_mois(d):
    """datetime -> '13 déc.'"""
    return f"{d.day} {MOIS_COURTS[d.month - 1]}" if d else ""


@app.template_filter("heure")
def heure(d):
    return d.strftime("%H:%M") if d else ""


def erreur_de(champ):
    """Message d'erreur à afficher sous le champ `champ`, s'il est en cause (sinon None)."""
    messages = get_flashed_messages(with_categories=True)
    if champ in [m for c, m in messages if c == "champ"]:
        return next((m for c, m in messages if c == "erreur"), None)
    return None


@app.template_filter("initiales")
def initiales(nom):
    parties = [p for p in (nom or "").split() if p]
    return "".join(p[0] for p in parties[:2]).upper() or "?"


@app.context_processor
def contexte_global():
    """Données affichées sur toutes les pages (barre latérale, en-tête)."""
    auj = date.today()
    try:
        profil = db.get_profil()
    except pymysql.MySQLError:
        # Base indisponible : la page d'erreur doit quand même s'afficher.
        profil = dict(db.PROFIL_DEFAUT)
    return {
        "pod": POD,
        "version": VERSION,
        "aujourdhui": f"{JOURS_LONGS[auj.weekday()]} {auj.day} {MOIS[auj.month - 1]}",
        "profil": profil,
        "profil_nom": f"{profil['prenom']} {profil['nom']}".strip(),
        "couleurs_avatar": COULEURS_AVATAR,
        "erreur_de": erreur_de,
        "utilisateur": g.get("utilisateur"),
    }


# Couleur d'avatar choisie dans le profil -> (fond, texte), contraste vérifié (AA).
COULEURS_AVATAR = {
    "rouge": ("#FDECEE", "#9E0B23"),
    "bordeaux": ("#9E0B23", "#FFFFFF"),
    "gris": ("#E5E7EB", "#1F2430"),
    "vert": ("#E7F5EC", "#127A3E"),
}


@app.route("/profil", methods=["GET", "POST"])
def profil_page():
    if request.method == "POST":
        try:
            db.modifier_profil(request.form)
            flash("Profil mis à jour.", "succes")
            return redirect(url_for("profil_page"))
        except db.ErreurMetier as e:
            signaler(e)
            return render_template("profil.html", page="profil", form=request.form), 400
    return render_template("profil.html", page="profil", form=None)


def signaler(erreur):
    """Message d'erreur en haut de page + nom du champ fautif (pour l'erreur sous le champ)."""
    flash(str(erreur), "erreur")
    if getattr(erreur, "champ", None):
        flash(erreur.champ, "champ")


def _operation(tx):
    """Prépare une transaction pour l'affichage (libellé, sens, signe)."""
    nom, credit = TYPES[tx["type"]]
    return {**tx, "type_nom": nom, "credit": credit,
            "montant_signe": ("+" if credit else "−") + argent(tx["montant"])}


# ---------- Sondes Kubernetes ----------

@app.get("/health")
def health():
    return {"status": "ok", "pod": POD}, 200


@app.get("/ready")
def ready():
    ok = db.ping()
    return {"status": "ready" if ok else "db-unavailable"}, (200 if ok else 503)


# ---------- Pages ----------

@app.get("/")
def vue_ensemble():
    tri = request.args.get("tri", "recent")
    svc = request.args.get("svc", "web")
    comptes = db.lister_comptes(tri)
    total = sum((c["solde"] for c in comptes), Decimal("0"))

    # Activité des 7 derniers jours (barres doubles crédits / débits).
    brut = db.activite_7_jours()
    auj = date.today()
    jours = []
    for i in range(6, -1, -1):
        d = auj - timedelta(days=i)
        ligne = brut.get(d, {})
        jours.append({"label": "Auj." if i == 0 else JOURS[d.weekday()],
                      "credits": ligne.get("credits") or Decimal("0"),
                      "debits": ligne.get("debits") or Decimal("0")})
    echelle = max([max(j["credits"], j["debits"]) for j in jours] + [Decimal("1")])
    pic = max(range(7), key=lambda k: jours[k]["credits"] + jours[k]["debits"])
    for k, j in enumerate(jours):
        j["h_credits"] = int(j["credits"] / echelle * 100)
        j["h_debits"] = int(j["debits"] / echelle * 100)
        j["pic"] = k == pic and (j["credits"] + j["debits"]) > 0

    t = db.totaux_semaine()
    totaux = {
        "depots": (t.get("DEPOT") or {}).get("total", 0),
        "retraits": (t.get("RETRAIT") or {}).get("total", 0),
        "virements": (t.get("VIREMENT_EMIS") or {}).get("total", 0),
        "nb_virements": (t.get("VIREMENT_EMIS") or {}).get("nb", 0),
    }

    # Répartition des avoirs : 3 plus gros comptes + autres (jauge demi-cercle).
    couleurs = ["#C8102E", "#0F172A", "#64748B", "#CBD5E1"]
    segments, decalage = [], 0
    if total > 0:
        tries = sorted(comptes, key=lambda c: c["solde"], reverse=True)
        parts = [(c["titulaire"], c["solde"]) for c in tries[:3]]
        reste = sum((c["solde"] for c in tries[3:]), Decimal("0"))
        if reste > 0:
            parts.append(("Autres", reste))
        for k, (nom, montant) in enumerate(parts):
            pct = round(float(montant / total * 100))
            segments.append({"nom": nom, "pct": pct, "couleur": couleurs[k], "decalage": -decalage})
            decalage += pct

    # Santé du service : vraies valeurs mesurées par ce pod.
    debut = time.perf_counter()
    db_ok = db.ping()
    latence = round((time.perf_counter() - debut) * 1000)
    services = {
        "web": {"valeur": "En ligne", "etat": "Pod actif", "gauche": "Frontend Flask", "droite": POD},
        "mysql": {"valeur": "En ligne" if db_ok else "Hors ligne",
                  "etat": f"Réponse en {latence} ms" if db_ok else "Connexion impossible",
                  "gauche": "MySQL 8.0", "droite": f"{len(comptes)} comptes"},
        "version": {"valeur": VERSION, "etat": "Image déployée",
                    "gauche": "Version de l'image", "droite": "Python 3.12 · Gunicorn"},
    }

    return render_template(
        "index.html",
        page="accueil", tri=tri, svc=svc if svc in services else "web",
        comptes=comptes, carte=comptes[0] if comptes else None, total=total,
        operations=[_operation(o) for o in db.operations_recentes(6)],
        jours=jours, echelle=echelle, totaux=totaux, segments=segments,
        service=services.get(svc, services["web"]),
    )


@app.get("/comptes")
def liste_comptes():
    q = request.args.get("q", "").strip()[:100]
    tri = request.args.get("tri", "recent")
    if tri not in ("recent", "solde", "nom"):
        tri = "recent"
    comptes = db.rechercher_comptes(q, tri)
    return render_template("comptes.html", page="comptes", q=q, tri=tri, comptes=comptes,
                           total=sum((c["solde"] for c in comptes), Decimal("0")))


FILTRES_OPERATIONS = {
    "tout": ("Tout", None),
    "depots": ("Dépôts", ["DEPOT"]),
    "retraits": ("Retraits", ["RETRAIT"]),
    "virements": ("Virements", ["VIREMENT_EMIS", "VIREMENT_RECU"]),
}


@app.get("/operations")
def liste_operations():
    filtre = request.args.get("type", "tout")
    if filtre not in FILTRES_OPERATIONS:
        filtre = "tout"
    ops = db.toutes_operations(FILTRES_OPERATIONS[filtre][1], limite=100)
    return render_template("operations.html", page="operations", filtre=filtre,
                           filtres=[(cle, nom) for cle, (nom, _) in FILTRES_OPERATIONS.items()],
                           operations=[_operation(o) for o in ops])


@app.route("/comptes/nouveau", methods=["GET", "POST"])
def nouveau_compte():
    form = {"titulaire": "", "solde": "0,00"}
    if request.method == "POST":
        form = {"titulaire": request.form.get("titulaire", ""), "solde": request.form.get("solde", "")}
        try:
            compte_id, numero = db.creer_compte(form["titulaire"], form["solde"])
            flash(f"Compte {numero} créé pour {form['titulaire'].strip()}.", "succes")
            return redirect(url_for("detail_compte", compte_id=compte_id))
        except db.ErreurMetier as e:
            signaler(e)
    return render_template("nouveau.html", page="nouveau", form=form)


@app.get("/comptes/<int:compte_id>")
def detail_compte(compte_id):
    compte = db.get_compte(compte_id)
    if compte is None:
        abort(404)
    op = request.args.get("op", "depot")
    if op not in ("depot", "retrait", "virement"):
        op = "depot"
    autres = [c for c in db.lister_comptes("recent") if c["id"] != compte_id]
    return render_template(
        "compte.html",
        page="comptes", compte=compte, op=op, autres=autres,
        historique=[_operation(t) for t in db.historique(compte_id)],
        confirmer_suppression=request.args.get("supprimer") == "1",
    )


@app.post("/comptes/<int:compte_id>/operation")
def operation(compte_id):
    op = request.form.get("op", "depot")
    montant = request.form.get("montant", "")
    try:
        if op == "depot":
            m = db.deposer(compte_id, montant)
            flash(f"Dépôt de {argent(m)} effectué.", "succes")
        elif op == "retrait":
            m = db.retirer(compte_id, montant)
            flash(f"Retrait de {argent(m)} effectué.", "succes")
        elif op == "virement":
            m = db.virer(compte_id, request.form.get("destination", "0"), montant)
            flash(f"Virement de {argent(m)} effectué.", "succes")
        else:
            abort(400)
    except db.ErreurMetier as e:
        signaler(e)
    return redirect(url_for("detail_compte", compte_id=compte_id, op=op))


@app.post("/comptes/<int:compte_id>/supprimer")
def supprimer(compte_id):
    compte = db.get_compte(compte_id)
    if compte and db.supprimer_compte(compte_id):
        flash(f"Compte {compte['numero']} supprimé.", "succes")
    return redirect(url_for("vue_ensemble"))


# ---------- Erreurs ----------

@app.errorhandler(404)
def introuvable(_e):
    return render_template("erreur.html", page=None, titre="Page introuvable",
                           message="Ce compte ou cette page n'existe pas."), 404


@app.errorhandler(pymysql.MySQLError)
def base_indisponible(_e):
    return render_template("erreur.html", page=None, titre="Base de données indisponible",
                           message="La base MySQL ne répond pas. Réessayez dans quelques secondes."), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
