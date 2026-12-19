"""MiniBanque : règles métier de la banque en ligne.

Produits : compte chèques, compte d'épargne, carte de crédit.
Opérations : virement entre ses comptes, virement Interac (envoi, annulation, dépôt, refus,
dépôt automatique, expiration), paiement de factures (immédiat ou différé), dépôt mobile de
chèque, achats et retraits de démonstration, recherche dans les opérations.

Règle générale : toute opération qui modifie un solde s'exécute dans UNE transaction SQL, avec
les comptes verrouillés (SELECT ... FOR UPDATE) dans l'ordre croissant des id. Deux opérations
simultanées ne peuvent donc ni rendre un solde négatif ni dépasser une limite de crédit.
Pour une carte de crédit, `solde` est le montant dû (jamais négatif).
"""
import os
import re
import secrets
import string
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import pymysql
from werkzeug.security import check_password_hash, generate_password_hash

import db
from db import ErreurMetier

TRANSIT = "00123"                     # numéro de succursale (fictif)
INSTITUTION = "999"                   # numéro d'institution (fictif)

PRODUITS = {
    "CHEQUES": {
        "nom": "Compte chèques Essentiel", "court": "Chèques", "taux": Decimal("0.00"),
        "accroche": "Pour vos dépenses de tous les jours.",
        "avantages": ["Transactions illimitées", "Virements Interac sans frais", "Aucuns frais mensuels"],
    },
    "EPARGNE": {
        "nom": "Compte d'épargne Plus", "court": "Épargne", "taux": Decimal("1.25"),
        "accroche": "Faites fructifier votre argent.",
        "avantages": ["Intérêt de 1,25 % par année", "Virements sans frais vers vos comptes", "Aucun solde minimum"],
    },
    "CREDIT": {
        "nom": "Carte de crédit MiniBanque Remises", "court": "Carte de crédit", "taux": Decimal("20.99"),
        "accroche": "1 % en remises sur tous vos achats.",
        "avantages": ["Taux d'intérêt de 20,99 %", "Aucuns frais annuels", "Verrouillage de la carte en un clic"],
    },
}
LIMITES_CREDIT = [Decimal("500"), Decimal("1000"), Decimal("2500"), Decimal("5000")]
MAX_COMPTES = {"CHEQUES": 3, "EPARGNE": 3, "CREDIT": 2}

INTERAC_MAX = Decimal("3000.00")         # par virement
INTERAC_PAR_JOUR = Decimal("3000.00")    # sur 24 heures
INTERAC_JOURS = 30                       # expiration d'un virement non déposé
INTERAC_ESSAIS = 3                       # réponses incorrectes avant annulation
CHEQUE_MAX = Decimal("2500.00")          # par dépôt mobile
CHEQUE_PAR_JOUR = Decimal("5000.00")     # total des chèques déposés sur 24 heures (limite l'argent de démonstration)
FACTURE_MAX = Decimal("25000.00")
RETRAIT_MAX = Decimal("1000.00")         # par retrait au guichet

FOURNISSEURS = {
    "HYDRO": ("Hydro-Québec", "Électricité"),
    "ENERGIR": ("Énergir", "Gaz naturel"),
    "VIDEOTRON": ("Vidéotron", "Télécommunications"),
    "BELL": ("Bell Canada", "Télécommunications"),
    "TELUS": ("TELUS Mobilité", "Télécommunications"),
    "QUEBEC": ("Ville de Québec, taxes municipales", "Taxes"),
    "SAGUENAY": ("Ville de Saguenay, taxes municipales", "Taxes"),
    "UQAC": ("UQAC, droits de scolarité", "Éducation"),
    "REVENUQC": ("Revenu Québec, impôt des particuliers", "Gouvernement"),
    "ARC": ("Agence du revenu du Canada, impôt", "Gouvernement"),
}
MARCHANDS = ["IGA Chicoutimi", "Metro Plus", "Tim Hortons", "Pharmaprix", "Amazon.ca",
             "Station-service Esso", "Cinéma Odyssée", "SAQ", "Uber", "Restaurant La Cuisine"]

TYPES_MOUVEMENT = {
    "BIENVENUE": "Dépôt de bienvenue", "VIREMENT": "Virement", "INTERAC_EMIS": "Virement Interac envoyé",
    "INTERAC_RECU": "Virement Interac reçu", "INTERAC_RETOUR": "Virement Interac retourné",
    "FACTURE": "Paiement de facture", "DEPOT_CHEQUE": "Dépôt de chèque", "ACHAT": "Achat",
    "PAIEMENT_CARTE": "Paiement de carte", "RETRAIT": "Retrait", "OUVERTURE": "Dépôt d'ouverture",
    "INTERET": "Intérêts",
}


# ---------- Formats et petites aides ----------

def argent(valeur):
    """Decimal('12480') -> '12 480,00 $' (format québécois)."""
    texte = f"{Decimal(valeur or 0):,.2f}".replace(",", "\u202f").replace(".", ",")
    return f"{texte}\xa0$"


def montant(valeur, champ="montant", maxi=None):
    """'1 200,50' ou '1200.5' -> Decimal strictement positif, 2 décimales."""
    texte = re.sub(r"[\s\u00a0\u202f$]", "", str(valeur or "")).replace(",", ".")
    if not texte:
        raise ErreurMetier("Indiquez un montant.", champ)
    try:
        m = Decimal(texte)
    except InvalidOperation:
        raise ErreurMetier("Montant invalide : saisissez un nombre, par exemple 125,50.", champ)
    if m != m.quantize(Decimal("0.01")):
        raise ErreurMetier("Le montant ne peut pas avoir plus de deux décimales.", champ)
    if m <= 0:
        raise ErreurMetier("Le montant doit être plus grand que 0 $.", champ)
    if maxi is not None and m > maxi:
        raise ErreurMetier(f"Le montant maximal est de {argent(maxi)}.", champ)
    if m >= Decimal("10000000"):
        raise ErreurMetier("Montant trop élevé.", champ)
    return m.quantize(Decimal("0.01"))


def nouvelle_reference(prefixe="", longueur=8):
    alphabet = string.ascii_uppercase.replace("O", "").replace("I", "") + "23456789"
    return prefixe + "".join(secrets.choice(alphabet) for _ in range(longueur))


def _luhn(chiffres):
    total = 0
    for i, c in enumerate(reversed(chiffres)):
        n = int(c)
        if i % 2 == 0:
            n *= 2
            n = n - 9 if n > 9 else n
        total += n
    return str((10 - total % 10) % 10)


def nouveau_numero_carte(prefixe):
    """Numéro fictif de 16 chiffres, valide selon l'algorithme de Luhn, unique en base."""
    while True:
        corps = prefixe + "".join(str(secrets.randbelow(10)) for _ in range(15 - len(prefixe)))
        numero = corps + _luhn(corps)
        if not db.un("SELECT 1 AS x FROM clients WHERE numero_carte = %s UNION "
                     "SELECT 1 FROM comptes_bancaires WHERE numero = %s", (numero, numero)):
            return numero


def _nouveau_numero_compte(cur):
    while True:
        numero = f"{TRANSIT}-{secrets.randbelow(10 ** 7):07d}"
        cur.execute("SELECT 1 FROM comptes_bancaires WHERE numero = %s", (numero,))
        if not cur.fetchone():
            return numero


def age(date_naissance):
    auj = date.today()
    return auj.year - date_naissance.year - ((auj.month, auj.day) < (date_naissance.month, date_naissance.day))


def masque(numero):
    """'5000121234567890' -> '•••• 7890' ; '00123-1234567' -> '•••4567'."""
    chiffres = re.sub(r"\D", "", numero or "")
    return f"•••• {chiffres[-4:]}" if len(chiffres) == 16 else f"•••{chiffres[-4:]}"


def libelle(c):
    """Nom court d'un compte, comme dans une application bancaire : « Chèques •••4567 »."""
    base = c.get("surnom") or PRODUITS[c["type"]]["court"]
    return f"{base} {masque(c['numero'])}"


def disponible(c):
    if c["type"] == "CREDIT":
        return (c["limite_credit"] or Decimal("0")) - c["solde"]
    return c["solde"]


def infos_carte(c):
    """Paiement minimum (3 % du solde, au moins 10 $) et date d'échéance (le 21 du mois suivant)."""
    solde = c["solde"]
    minimum = Decimal("0.00") if solde <= 0 else min(solde, max(Decimal("10.00"), (solde * Decimal("0.03")).quantize(Decimal("0.01"), ROUND_HALF_UP)))
    auj = date.today()
    echeance = date(auj.year + (auj.month == 12), auj.month % 12 + 1, 21)
    return {"minimum": minimum, "echeance": echeance, "disponible": disponible(c)}


# ---------- Lecture ----------

def comptes(client_id, ouverts=True):
    sql = "SELECT * FROM comptes_bancaires WHERE client_id = %s"
    if ouverts:
        sql += " AND statut = 'OUVERT'"
    sql += " ORDER BY FIELD(type, 'CHEQUES', 'EPARGNE', 'CREDIT'), date_ouverture, id"
    return db.tous(sql, (client_id,))


def compte(client_id, compte_id):
    try:
        compte_id = int(compte_id)
    except (TypeError, ValueError):
        return None
    return db.un("SELECT * FROM comptes_bancaires WHERE id = %s AND client_id = %s", (compte_id, client_id))


def _compte_ouvert(client_id, compte_id, champ, types=None, message="Choisissez un compte."):
    c = compte(client_id, compte_id)
    if c is None or c["statut"] != "OUVERT" or (types and c["type"] not in types):
        raise ErreurMetier(message, champ)
    return c


def synthese(client_id):
    liste = comptes(client_id)
    return {
        "bancaires": [c for c in liste if c["type"] != "CREDIT"],
        "cartes": [c for c in liste if c["type"] == "CREDIT"],
        "avoirs": sum((c["solde"] for c in liste if c["type"] != "CREDIT"), Decimal("0")),
        "dettes": sum((c["solde"] for c in liste if c["type"] == "CREDIT"), Decimal("0")),
    }


def mouvements_recents(client_id, limite=8):
    return db.tous(
        "SELECT m.*, c.type AS compte_type, c.numero, c.surnom, c.produit FROM mouvements m "
        "JOIN comptes_bancaires c ON c.id = m.compte_id WHERE c.client_id = %s "
        "ORDER BY m.date_op DESC, m.id DESC LIMIT %s", (client_id, limite))


def rechercher(client_id, q="", compte_id=None, du=None, au=None, mini=None, maxi=None, sens=None, limite=200):
    """Recherche dans les opérations du client : texte, compte, période, montant, crédits ou débits."""
    sql = ("SELECT m.*, c.type AS compte_type, c.numero, c.surnom, c.produit FROM mouvements m "
           "JOIN comptes_bancaires c ON c.id = m.compte_id WHERE c.client_id = %s")
    params = [client_id]
    if q:
        sql += " AND (m.description LIKE %s OR m.reference LIKE %s OR CAST(m.montant AS CHAR) LIKE %s)"
        motif = f"%{q}%"
        params += [motif, motif, f"{q.replace(',', '.')}%"]
    if compte_id:
        sql += " AND m.compte_id = %s"
        params.append(compte_id)
    if du:
        sql += " AND m.date_op >= %s"
        params.append(du)
    if au:
        sql += " AND m.date_op < %s + INTERVAL 1 DAY"
        params.append(au)
    if mini is not None:
        sql += " AND m.montant >= %s"
        params.append(mini)
    if maxi is not None:
        sql += " AND m.montant <= %s"
        params.append(maxi)
    if sens in ("C", "D"):
        sql += " AND m.sens = %s"
        params.append(sens)
    sql += " ORDER BY m.date_op DESC, m.id DESC LIMIT %s"
    params.append(limite)
    return db.tous(sql, params)


# ---------- Mouvement élémentaire (dans une transaction) ----------

def _verrouiller(cur, ids):
    ids = sorted({int(i) for i in ids})
    cur.execute("SELECT * FROM comptes_bancaires WHERE id IN (" + ",".join(["%s"] * len(ids)) + ") "
                "ORDER BY id FOR UPDATE", ids)
    return {c["id"]: c for c in cur.fetchall()}


MOIS_LONGS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
              "novembre", "décembre"]


def _mois_suivant(d):
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def _interets(cur, c):
    """Intérêts de l'épargne (versés au client) et de la carte de crédit (ajoutés au solde dû).

    Ils courent chaque jour sur le solde (taux annuel / 365) et sont versés le 1er de chaque mois, avec une
    ligne « Intérêts » au relevé. Le calcul est fait au moment où le compte est touché ou consulté, sous verrou :
    il est donc le même sur tous les pods. Simplification : pas de période de grâce sur la carte de crédit.
    """
    if c["type"] == "CHEQUES" or not c["taux"] or c["statut"] != "OUVERT":
        return
    auj = date.today()
    debut_mois = auj.replace(day=1)
    depuis = c["maj_interets"] or c["date_ouverture"].date()
    courus = Decimal(c["interets_courus"] or 0)
    avant = (c["solde"], courus, c["maj_interets"])

    def courir(jusqua):
        nonlocal depuis, courus
        jours = (jusqua - depuis).days
        if jours > 0:
            if c["solde"] > 0:
                courus += c["solde"] * Decimal(c["taux"]) / 100 / 365 * jours
            depuis = jusqua

    while depuis < debut_mois:                      # chaque mois écoulé depuis la dernière mise à jour
        fin = _mois_suivant(depuis)
        mois = depuis
        courir(fin)
        m = courus.quantize(Decimal("0.01"), ROUND_HALF_UP)
        courus = Decimal("0")
        if m > 0:
            nouveau = c["solde"] + m
            credit = c["type"] == "EPARGNE"
            cur.execute("INSERT INTO mouvements (compte_id, sens, type, description, montant, solde_apres, reference) "
                        "VALUES (%s, %s, 'INTERET', %s, %s, %s, %s)",
                        (c["id"], "C" if credit else "D",
                         f"Intérêts de {MOIS_LONGS[mois.month - 1]} {mois.year}", m, nouveau, nouvelle_reference("IN")))
            c["solde"] = nouveau
    courir(auj)
    if (c["solde"], courus, c["maj_interets"]) != avant or c["maj_interets"] != depuis:
        cur.execute("UPDATE comptes_bancaires SET solde = %s, interets_courus = %s, maj_interets = %s WHERE id = %s",
                    (c["solde"], courus.quantize(Decimal("0.000001")), depuis, c["id"]))
        c["interets_courus"], c["maj_interets"] = courus, depuis


def mettre_a_jour_interets(client_id):
    """Verse les intérêts échus des comptes d'épargne et cartes d'un client (appelé à l'affichage)."""
    auj = date.today()
    ids = [c["id"] for c in comptes(client_id)
           if c["type"] != "CHEQUES" and (c["maj_interets"] or c["date_ouverture"].date()) < auj]
    if ids:
        def faire(cur):
            for c in _verrouiller(cur, ids).values():
                _interets(cur, c)
        _transaction(faire)


def traiter_taches():
    """Tâches de fond (à lancer chaque jour par un CronJob) : paiements prévus, virements expirés, intérêts."""
    for ligne in db.tous("SELECT DISTINCT client_id FROM paiements_factures WHERE statut = 'PREVU' AND date_prevue <= CURDATE()"):
        traiter_echeances(ligne["client_id"])
    expirer_interac(force=True)
    db.ecrire("DELETE FROM jetons_operation WHERE date_op < NOW() - INTERVAL 7 DAY")
    for ligne in db.tous("SELECT DISTINCT client_id FROM comptes_bancaires WHERE statut = 'OUVERT' AND type <> 'CHEQUES' "
                         "AND (maj_interets IS NULL OR maj_interets < CURDATE())"):
        mettre_a_jour_interets(ligne["client_id"])


def _appliquer(cur, c, m, sortie, type_, description, reference=""):
    """Débite (sortie=True) ou crédite un compte et inscrit le mouvement au relevé."""
    if c["statut"] != "OUVERT":
        raise ErreurMetier(f"Le compte {libelle(c)} est fermé.")
    _interets(cur, c)
    if c["type"] == "CREDIT":
        if sortie:
            if c["verrouille"]:
                raise ErreurMetier("Cette carte est verrouillée : déverrouillez-la avant de l'utiliser.", "source")
            nouveau = c["solde"] + m
            if nouveau > c["limite_credit"]:
                raise ErreurMetier(f"Crédit disponible insuffisant : il reste {argent(disponible(c))} sur cette carte.", "montant")
        else:
            if m > c["solde"]:
                raise ErreurMetier(f"Le paiement dépasse le solde dû de la carte ({argent(c['solde'])}).", "montant")
            nouveau = c["solde"] - m
    else:
        if sortie:
            if m > c["solde"]:
                raise ErreurMetier(f"Fonds insuffisants : le solde disponible est de {argent(c['solde'])}.", "montant")
            nouveau = c["solde"] - m
        else:
            nouveau = c["solde"] + m
    cur.execute("UPDATE comptes_bancaires SET solde = %s WHERE id = %s", (nouveau, c["id"]))
    cur.execute("INSERT INTO mouvements (compte_id, sens, type, description, montant, solde_apres, reference) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (c["id"], "D" if sortie else "C", type_, description[:140], m, nouveau, reference))
    c["solde"] = nouveau


def _transaction(fonction):
    """Exécute fonction(cur) dans une transaction : commit si tout va bien, rollback sinon."""
    base = db.get_db()
    try:
        with base.cursor() as cur:
            resultat = fonction(cur)
        base.commit()
        return resultat
    except Exception:
        base.rollback()
        raise


# ---------- Ouvrir et fermer un compte ----------

def creer_compte(cur, client_id, type_, surnom="", limite=None):
    produit = PRODUITS[type_]
    numero = nouveau_numero_carte("500012") if type_ == "CREDIT" else _nouveau_numero_compte(cur)
    cur.execute("INSERT INTO comptes_bancaires (client_id, type, produit, surnom, numero, limite_credit, taux) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (client_id, type_, produit["nom"], surnom, numero, limite, produit["taux"]))
    cur.execute("SELECT * FROM comptes_bancaires WHERE id = %s", (cur.lastrowid,))
    return cur.fetchone()


def ouvrir_compte(client, form):
    type_ = form.get("type", "")
    if type_ not in PRODUITS:
        raise ErreurMetier("Choisissez le produit à ouvrir.", "type")
    ouverts = [c for c in comptes(client["id"]) if c["type"] == type_]
    if len(ouverts) >= MAX_COMPTES[type_]:
        raise ErreurMetier(f"Vous avez déjà {MAX_COMPTES[type_]} produits de ce type : c'est le maximum en ligne.", "type")
    surnom = re.sub(r"\s+", " ", form.get("surnom", "")).strip()
    if len(surnom) > 40:
        raise ErreurMetier("Le surnom dépasse 40 caractères.", "surnom")
    limite, source, depot = None, None, None
    if type_ == "CREDIT":
        if age(client["date_naissance"]) < 18:
            raise ErreurMetier("Il faut avoir 18 ans ou plus pour obtenir une carte de crédit.", "type")
        if not any(c["type"] == "CHEQUES" for c in comptes(client["id"])):
            raise ErreurMetier("Une carte de crédit demande un compte chèques MiniBanque ouvert.", "type")
        try:
            limite = Decimal(form.get("limite", ""))
        except InvalidOperation:
            limite = None
        if limite not in LIMITES_CREDIT:
            raise ErreurMetier("Choisissez une limite de crédit.", "limite")
    elif form.get("depot", "").strip():
        depot = montant(form.get("depot"), "depot")
        source = _compte_ouvert(client["id"], form.get("source"), "source", ("CHEQUES", "EPARGNE"),
                                "Choisissez le compte qui approvisionne le nouveau compte.")
        if depot > source["solde"]:
            raise ErreurMetier(f"Fonds insuffisants : {libelle(source)} a {argent(source['solde'])}.", "depot")

    def faire(cur):
        src = _verrouiller(cur, [source["id"]])[source["id"]] if source else None
        nouveau = creer_compte(cur, client["id"], type_, surnom, limite)
        if src:
            ref = nouvelle_reference("VI")
            _appliquer(cur, src, depot, True, "VIREMENT", f"Virement vers {libelle(nouveau)}", ref)
            _appliquer(cur, nouveau, depot, False, "OUVERTURE", f"Dépôt d'ouverture de {libelle(src)}", ref)
        return nouveau["id"]
    return _transaction(faire)


def fermer_compte(client, compte_id):
    def faire(cur):
        c = compte(client["id"], compte_id)
        if c is None or c["statut"] != "OUVERT":
            raise ErreurMetier("Compte introuvable ou déjà fermé.")
        c = _verrouiller(cur, [c["id"]])[c["id"]]
        if c["solde"] != 0:
            raise ErreurMetier("Payez d'abord le solde dû de la carte." if c["type"] == "CREDIT"
                               else f"Le solde doit être de 0,00 $ : virez d'abord les {argent(c['solde'])} vers un autre compte.")
        cur.execute("SELECT COUNT(*) AS n FROM virements_interac WHERE compte_source_id = %s AND statut = 'EN_ATTENTE'", (c["id"],))
        if cur.fetchone()["n"]:
            raise ErreurMetier("Un virement Interac envoyé depuis ce compte est en attente : annulez-le ou attendez son dépôt.")
        cur.execute("SELECT COUNT(*) AS n FROM paiements_factures WHERE compte_id = %s AND statut = 'PREVU'", (c["id"],))
        if cur.fetchone()["n"]:
            raise ErreurMetier("Des paiements de factures prévus utilisent ce compte : annulez-les d'abord.")
        autres = [a for a in comptes(client["id"]) if a["id"] != c["id"]]
        if not autres:
            raise ErreurMetier("C'est votre dernier produit : gardez au moins un compte ouvert.")
        if c["type"] == "CHEQUES" and not any(a["type"] == "CHEQUES" for a in autres) and any(a["type"] == "CREDIT" for a in autres):
            raise ErreurMetier("Votre carte de crédit demande un compte chèques : fermez d'abord la carte.")
        cur.execute("UPDATE comptes_bancaires SET statut = 'FERME', date_fermeture = NOW() WHERE id = %s", (c["id"],))
        cur.execute("UPDATE clients SET autodepot_compte_id = NULL WHERE id = %s AND autodepot_compte_id = %s",
                    (client["id"], c["id"]))
        return c
    return _transaction(faire)


def renommer_compte(client, compte_id, surnom):
    surnom = re.sub(r"\s+", " ", surnom or "").strip()
    if len(surnom) > 40:
        raise ErreurMetier("Le surnom dépasse 40 caractères.", "surnom")
    db.ecrire("UPDATE comptes_bancaires SET surnom = %s WHERE id = %s AND client_id = %s", (surnom, compte_id, client["id"]))


# ---------- Virement entre mes comptes ----------

def preparer_virement(client, form):
    src = _compte_ouvert(client["id"], form.get("source"), "source", message="Choisissez le compte de provenance.")
    dst = _compte_ouvert(client["id"], form.get("destination"), "destination", message="Choisissez le compte de destination.")
    if src["id"] == dst["id"]:
        raise ErreurMetier("Choisissez deux comptes différents.", "destination")
    if src["type"] == "CREDIT":
        raise ErreurMetier("Les avances de fonds ne sont pas offertes en ligne : virez depuis un compte chèques ou épargne.", "source")
    m = montant(form.get("montant"))
    if m > src["solde"]:
        raise ErreurMetier(f"Fonds insuffisants : {libelle(src)} a {argent(src['solde'])}.", "montant")
    if dst["type"] == "CREDIT":
        if dst["solde"] == 0:
            raise ErreurMetier("Cette carte n'a aucun solde à payer.", "destination")
        if m > dst["solde"]:
            raise ErreurMetier(f"Le paiement dépasse le solde dû de la carte ({argent(dst['solde'])}).", "montant")
    return {"source": src, "destination": dst, "montant": m}


def executer_virement(client, form):
    p = preparer_virement(client, form)
    ref = nouvelle_reference("VI")

    def faire(cur):
        cs = _verrouiller(cur, [p["source"]["id"], p["destination"]["id"]])
        src, dst = cs[p["source"]["id"]], cs[p["destination"]["id"]]
        carte = dst["type"] == "CREDIT"
        _appliquer(cur, src, p["montant"], True, "PAIEMENT_CARTE" if carte else "VIREMENT",
                   f"{'Paiement de carte' if carte else 'Virement vers'} {libelle(dst)}", ref)
        _appliquer(cur, dst, p["montant"], False, "PAIEMENT_CARTE" if carte else "VIREMENT",
                   "Paiement reçu, merci" if carte else f"Virement de {libelle(src)}", ref)
    _transaction(faire)
    return {"titre": "Virement effectué", "reference": ref, "lignes": [
        ("De", libelle(p["source"])), ("Vers", libelle(p["destination"])), ("Montant", argent(p["montant"]))]}


# ---------- Virements Interac ----------

COURRIEL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")


def normaliser_courriel(valeur, champ="courriel"):
    c = (valeur or "").strip().lower()
    if not COURRIEL.fullmatch(c) or len(c) > 120:
        raise ErreurMetier("Adresse courriel invalide.", champ)
    return c


def contacts(client_id):
    return db.tous("SELECT * FROM contacts_interac WHERE client_id = %s ORDER BY nom", (client_id,))


def ajouter_contact(client, nom, courriel):
    nom = re.sub(r"\s+", " ", nom or "").strip()
    if not 2 <= len(nom) <= 80:
        raise ErreurMetier("Indiquez le nom du destinataire (2 à 80 caractères).", "nom")
    courriel = normaliser_courriel(courriel)
    if courriel == client["courriel"]:
        raise ErreurMetier("Vous ne pouvez pas vous ajouter vous-même comme destinataire.", "courriel")
    try:
        db.ecrire("INSERT INTO contacts_interac (client_id, nom, courriel) VALUES (%s, %s, %s)", (client["id"], nom, courriel))
    except pymysql.err.IntegrityError:
        raise ErreurMetier("Ce destinataire est déjà dans votre liste.", "courriel")
    return db.un("SELECT * FROM contacts_interac WHERE client_id = %s AND courriel = %s", (client["id"], courriel))


def supprimer_contact(client, contact_id):
    return db.ecrire("DELETE FROM contacts_interac WHERE id = %s AND client_id = %s", (contact_id, client["id"]))


def _client_autodepot(courriel):
    """Client MiniBanque inscrit au dépôt automatique pour ce courriel (vérifié), avec son compte de dépôt."""
    return db.un("SELECT cl.id, cl.prenom, cl.nom, c.id AS compte_id FROM clients cl "
                 "JOIN comptes_bancaires c ON c.id = cl.autodepot_compte_id AND c.statut = 'OUVERT' "
                 "WHERE cl.courriel = %s AND cl.courriel_verifie = 1", (courriel,))


def _exiger_courriel_verifie(client):
    if not client["courriel_verifie"]:
        raise ErreurMetier("Vérifiez d'abord votre courriel (Paramètres) : il sert à recevoir les virements Interac.")


def envoye_24h(client_id):
    ligne = db.un("SELECT COALESCE(SUM(montant), 0) AS total FROM virements_interac WHERE expediteur_id = %s "
                  "AND date_envoi > NOW() - INTERVAL 1 DAY AND statut IN ('EN_ATTENTE', 'DEPOSE')", (client_id,))
    return ligne["total"]


def preparer_interac(client, form):
    src = _compte_ouvert(client["id"], form.get("source"), "source", ("CHEQUES", "EPARGNE"),
                         "Choisissez un compte chèques ou épargne.")
    try:
        contact = db.un("SELECT * FROM contacts_interac WHERE id = %s AND client_id = %s",
                        (int(form.get("contact", 0)), client["id"]))
    except ValueError:
        contact = None
    if contact is None:
        raise ErreurMetier("Choisissez un destinataire.", "contact")
    m = montant(form.get("montant"), maxi=INTERAC_MAX)
    if m > src["solde"]:
        raise ErreurMetier(f"Fonds insuffisants : {libelle(src)} a {argent(src['solde'])}.", "montant")
    reste = INTERAC_PAR_JOUR - envoye_24h(client["id"])
    if m > reste:
        raise ErreurMetier(f"Limite de {argent(INTERAC_PAR_JOUR)} par 24 heures : vous pouvez encore envoyer {argent(max(reste, 0))}.", "montant")
    message = (form.get("message") or "").strip()
    if len(message) > 250:
        raise ErreurMetier("Le message dépasse 250 caractères.", "message")
    auto = _client_autodepot(contact["courriel"])
    question = reponse = None
    if not auto:
        question = re.sub(r"\s+", " ", form.get("question") or "").strip()
        reponse = (form.get("reponse") or "").strip()
        if not 5 <= len(question) <= 100:
            raise ErreurMetier("Écrivez une question de sécurité (5 à 100 caractères).", "question")
        if not 3 <= len(reponse) <= 25 or " " in reponse:
            raise ErreurMetier("La réponse doit avoir de 3 à 25 caractères, sans espace.", "reponse")
        if reponse.lower() in question.lower() or (message and reponse.lower() in message.lower()):
            raise ErreurMetier("La réponse ne doit pas apparaître dans la question ni dans le message.", "reponse")
    return {"source": src, "contact": contact, "montant": m, "message": message,
            "question": question, "reponse": reponse, "autodepot": auto}


def executer_interac(client, form):
    p = preparer_interac(client, form)
    ref = nouvelle_reference("CA")
    expediteur = f"{client['prenom']} {client['nom']}"

    def faire(cur):
        ids = [p["source"]["id"]] + ([p["autodepot"]["compte_id"]] if p["autodepot"] else [])
        cs = _verrouiller(cur, ids)
        _appliquer(cur, cs[p["source"]["id"]], p["montant"], True, "INTERAC_EMIS",
                   f"Virement Interac à {p['contact']['nom']}", ref)
        statut, depot = "EN_ATTENTE", None
        if p["autodepot"]:
            depot = p["autodepot"]["compte_id"]
            _appliquer(cur, cs[depot], p["montant"], False, "INTERAC_RECU", f"Virement Interac de {expediteur}", ref)
            statut = "DEPOSE"
        cur.execute(
            "INSERT INTO virements_interac (reference, expediteur_id, compte_source_id, destinataire_nom, "
            "destinataire_courriel, montant, message, question, reponse_hache, statut, compte_depot_id, "
            "date_expiration, date_traitement) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, NOW() + INTERVAL %s DAY, %s)",
            (ref, client["id"], p["source"]["id"], p["contact"]["nom"], p["contact"]["courriel"], p["montant"],
             p["message"], p["question"], generate_password_hash(p["reponse"].lower()) if p["reponse"] else None,
             statut, depot, INTERAC_JOURS, datetime.now() if depot else None))
    _transaction(faire)
    lignes = [("De", libelle(p["source"])), ("À", f"{p['contact']['nom']} ({p['contact']['courriel']})"),
              ("Montant", argent(p["montant"])), ("Frais", "0,00 $")]
    note = ("Le destinataire est inscrit au dépôt automatique : l'argent est déjà dans son compte." if p["autodepot"]
            else f"Le destinataire reçoit un avis par courriel. Il a {INTERAC_JOURS} jours pour déposer le virement ; "
                 "vous pouvez l'annuler tant qu'il n'est pas déposé. Communiquez-lui la réponse autrement que par courriel.")
    return {"titre": "Virement Interac envoyé", "reference": ref, "lignes": lignes, "note": note}


def _retourner(cur, v, statut, raison):
    """Remet l'argent d'un virement Interac non déposé dans le compte de l'expéditeur."""
    src = _verrouiller(cur, [v["compte_source_id"]])[v["compte_source_id"]]
    if src["statut"] != "OUVERT":       # compte fermé entre-temps : impossible normalement (fermeture bloquée)
        src["statut"] = "OUVERT"
    _appliquer(cur, src, v["montant"], False, "INTERAC_RETOUR", f"{raison} : {v['destinataire_nom']}", v["reference"])
    cur.execute("UPDATE virements_interac SET statut = %s, date_traitement = NOW() WHERE id = %s", (statut, v["id"]))


_derniere_expiration = 0.0


def expirer_interac(force=False):
    """Virements non déposés après 30 jours : expirés, argent retourné à l'expéditeur.

    Appelé à l'affichage de certaines pages : au plus une fois par minute et par pod (pas d'écriture inutile
    à chaque requête). Le CronJob quotidien (flask traiter-taches) le fait aussi, avec force=True.
    """
    global _derniere_expiration
    if not force and time.monotonic() - _derniere_expiration < 60:
        return
    _derniere_expiration = time.monotonic()
    for v in db.tous("SELECT id FROM virements_interac WHERE statut = 'EN_ATTENTE' AND date_expiration < NOW() LIMIT 50"):
        def faire(cur, vid=v["id"]):
            cur.execute("SELECT * FROM virements_interac WHERE id = %s AND statut = 'EN_ATTENTE' FOR UPDATE", (vid,))
            ligne = cur.fetchone()
            if ligne:
                _retourner(cur, ligne, "EXPIRE", "Virement Interac expiré")
        _transaction(faire)


def annuler_interac(client, vid):
    def faire(cur):
        cur.execute("SELECT * FROM virements_interac WHERE id = %s AND expediteur_id = %s FOR UPDATE", (vid, client["id"]))
        v = cur.fetchone()
        if v is None:
            raise ErreurMetier("Virement introuvable.")
        if v["statut"] != "EN_ATTENTE":
            raise ErreurMetier("Ce virement ne peut plus être annulé : il a déjà été déposé, annulé ou a expiré.")
        _retourner(cur, v, "ANNULE", "Virement Interac annulé")
        return v
    return _transaction(faire)


def interac_a_deposer(client):
    if not client["courriel_verifie"]:
        return []
    return db.tous("SELECT v.*, c.prenom AS exp_prenom, c.nom AS exp_nom FROM virements_interac v "
                   "JOIN clients c ON c.id = v.expediteur_id WHERE v.destinataire_courriel = %s "
                   "AND v.statut = 'EN_ATTENTE' AND v.expediteur_id <> %s ORDER BY v.date_envoi DESC",
                   (client["courriel"], client["id"]))


def interac_recu(client, vid):
    if not client["courriel_verifie"]:
        return None
    return db.un("SELECT v.*, c.prenom AS exp_prenom, c.nom AS exp_nom FROM virements_interac v "
                 "JOIN clients c ON c.id = v.expediteur_id WHERE v.id = %s AND v.destinataire_courriel = %s "
                 "AND v.expediteur_id <> %s", (vid, client["courriel"], client["id"]))


def deposer_interac(client, vid, reponse, compte_id):
    _exiger_courriel_verifie(client)
    dest = _compte_ouvert(client["id"], compte_id, "compte", ("CHEQUES", "EPARGNE"), "Choisissez le compte de dépôt.")
    base = db.get_db()
    with base.cursor() as cur:
        cur.execute("SELECT * FROM virements_interac WHERE id = %s AND destinataire_courriel = %s "
                    "AND expediteur_id <> %s FOR UPDATE", (vid, client["courriel"], client["id"]))
        v = cur.fetchone()
        if v is None or v["statut"] != "EN_ATTENTE" or v["date_expiration"] < datetime.now():
            base.rollback()
            raise ErreurMetier("Ce virement n'est plus disponible : il a été déposé, annulé ou a expiré.")
        if not check_password_hash(v["reponse_hache"] or "", (reponse or "").strip().lower()):
            essais = v["tentatives"] + 1
            cur.execute("UPDATE virements_interac SET tentatives = %s WHERE id = %s", (essais, v["id"]))
            if essais >= INTERAC_ESSAIS:
                _retourner(cur, v, "ANNULE", "Virement Interac annulé (réponses incorrectes)")
                base.commit()
                raise ErreurMetier("Trop de réponses incorrectes : le virement est annulé et l'argent retourne à l'expéditeur.")
            base.commit()
            reste = INTERAC_ESSAIS - essais
            raise ErreurMetier(f"Réponse incorrecte. Il vous reste {reste} essai{'s' if reste > 1 else ''}.", "reponse")
        try:
            c = _verrouiller(cur, [dest["id"]])[dest["id"]]
            _appliquer(cur, c, v["montant"], False, "INTERAC_RECU",
                       f"Virement Interac de {_nom_expediteur(cur, v)}", v["reference"])
            cur.execute("UPDATE virements_interac SET statut = 'DEPOSE', compte_depot_id = %s, date_traitement = NOW() "
                        "WHERE id = %s", (dest["id"], v["id"]))
            base.commit()
        except Exception:
            base.rollback()
            raise
    return {"titre": "Virement Interac déposé", "reference": v["reference"], "lignes": [
        ("De", _nom_expediteur(None, v)), ("Dans", libelle(dest)), ("Montant", argent(v["montant"]))]}


def _nom_expediteur(cur, v):
    ligne = db.un("SELECT prenom, nom FROM clients WHERE id = %s", (v["expediteur_id"],))
    return f"{ligne['prenom']} {ligne['nom']}" if ligne else "un client"


def refuser_interac(client, vid):
    _exiger_courriel_verifie(client)

    def faire(cur):
        cur.execute("SELECT * FROM virements_interac WHERE id = %s AND destinataire_courriel = %s "
                    "AND statut = 'EN_ATTENTE' FOR UPDATE", (vid, client["courriel"]))
        v = cur.fetchone()
        if v is None:
            raise ErreurMetier("Ce virement n'est plus disponible.")
        _retourner(cur, v, "REFUSE", "Virement Interac refusé par le destinataire")
        return v
    return _transaction(faire)


def historique_interac(client):
    envoyes = db.tous("SELECT v.*, c.numero, c.surnom, c.type AS compte_type FROM virements_interac v "
                      "JOIN comptes_bancaires c ON c.id = v.compte_source_id WHERE v.expediteur_id = %s "
                      "ORDER BY v.date_envoi DESC LIMIT 100", (client["id"],))
    recus = db.tous("SELECT v.*, cl.prenom AS exp_prenom, cl.nom AS exp_nom FROM virements_interac v "
                    "JOIN clients cl ON cl.id = v.expediteur_id WHERE v.destinataire_courriel = %s "
                    "AND v.expediteur_id <> %s AND v.statut = 'DEPOSE' AND v.compte_depot_id IN "
                    "(SELECT id FROM comptes_bancaires WHERE client_id = %s) ORDER BY v.date_traitement DESC LIMIT 100",
                    (client["courriel"], client["id"], client["id"])) if client["courriel_verifie"] else []
    return envoyes, recus


def interac_envoye(client, vid):
    return db.un("SELECT v.*, c.numero, c.surnom, c.type AS compte_type FROM virements_interac v "
                 "JOIN comptes_bancaires c ON c.id = v.compte_source_id WHERE v.id = %s AND v.expediteur_id = %s",
                 (vid, client["id"]))


def regler_autodepot(client, compte_id):
    if compte_id:
        _exiger_courriel_verifie(client)
    if not compte_id:
        db.ecrire("UPDATE clients SET autodepot_compte_id = NULL WHERE id = %s", (client["id"],))
        return None
    c = _compte_ouvert(client["id"], compte_id, "autodepot", ("CHEQUES", "EPARGNE"), "Choisissez un compte chèques ou épargne.")
    db.ecrire("UPDATE clients SET autodepot_compte_id = %s WHERE id = %s", (c["id"], client["id"]))
    return c


# ---------- Paiement de factures ----------

def beneficiaires(client_id):
    lignes = db.tous("SELECT * FROM beneficiaires WHERE client_id = %s ORDER BY date_ajout", (client_id,))
    for b in lignes:
        b["nom"], b["categorie"] = FOURNISSEURS.get(b["fournisseur"], (b["fournisseur"], ""))
    return lignes


def ajouter_beneficiaire(client, fournisseur, reference, surnom=""):
    if fournisseur not in FOURNISSEURS:
        raise ErreurMetier("Choisissez un fournisseur dans la liste.", "fournisseur")
    reference = re.sub(r"[\s-]", "", reference or "").upper()
    if not re.fullmatch(r"[A-Z0-9]{6,20}", reference):
        raise ErreurMetier("Le numéro de compte du fournisseur doit avoir de 6 à 20 chiffres ou lettres (voir votre facture).", "reference")
    surnom = re.sub(r"\s+", " ", surnom or "").strip()[:40]
    try:
        db.ecrire("INSERT INTO beneficiaires (client_id, fournisseur, numero_reference, surnom) VALUES (%s, %s, %s, %s)",
                  (client["id"], fournisseur, reference, surnom))
    except pymysql.err.IntegrityError:
        raise ErreurMetier("Ce fournisseur, avec ce numéro de compte, est déjà dans votre liste.", "reference")


def supprimer_beneficiaire(client, bid):
    if db.un("SELECT 1 AS x FROM paiements_factures WHERE beneficiaire_id = %s AND client_id = %s AND statut = 'PREVU'",
             (bid, client["id"])):
        raise ErreurMetier("Des paiements prévus vers ce fournisseur existent : annulez-les d'abord.")
    db.ecrire("DELETE FROM beneficiaires WHERE id = %s AND client_id = %s", (bid, client["id"]))


def _date(valeur, champ):
    try:
        return date.fromisoformat((valeur or "").strip())
    except ValueError:
        raise ErreurMetier("Date invalide.", champ)


def preparer_facture(client, form):
    try:
        b = db.un("SELECT * FROM beneficiaires WHERE id = %s AND client_id = %s", (int(form.get("beneficiaire", 0)), client["id"]))
    except ValueError:
        b = None
    if b is None:
        raise ErreurMetier("Choisissez le fournisseur à payer.", "beneficiaire")
    b["nom"] = FOURNISSEURS.get(b["fournisseur"], (b["fournisseur"],))[0]
    src = _compte_ouvert(client["id"], form.get("source"), "source", message="Choisissez le compte à débiter.")
    m = montant(form.get("montant"), maxi=FACTURE_MAX)
    quand = _date(form.get("date") or date.today().isoformat(), "date")
    if quand < date.today():
        raise ErreurMetier("La date de paiement ne peut pas être passée.", "date")
    if quand > date.today() + timedelta(days=365):
        raise ErreurMetier("Un paiement peut être prévu au plus un an à l'avance.", "date")
    if quand == date.today() and m > disponible(src):
        raise ErreurMetier(f"Fonds insuffisants : {libelle(src)} a {argent(disponible(src))} de disponible.", "montant")
    return {"beneficiaire": b, "source": src, "montant": m, "date": quand}


def executer_facture(client, form):
    p = preparer_facture(client, form)
    conf = nouvelle_reference("FA")
    immediat = p["date"] == date.today()

    def faire(cur):
        if immediat:
            src = _verrouiller(cur, [p["source"]["id"]])[p["source"]["id"]]
            _appliquer(cur, src, p["montant"], True, "FACTURE", f"Paiement de facture, {p['beneficiaire']['nom']}", conf)
        cur.execute("INSERT INTO paiements_factures (confirmation, client_id, beneficiaire_id, fournisseur_nom, numero_reference, "
                    "compte_id, montant, date_prevue, statut, date_traitement) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (conf, client["id"], p["beneficiaire"]["id"], p["beneficiaire"]["nom"], p["beneficiaire"]["numero_reference"],
                     p["source"]["id"], p["montant"], p["date"], "EFFECTUE" if immediat else "PREVU",
                     datetime.now() if immediat else None))
    _transaction(faire)
    return {"titre": "Paiement effectué" if immediat else "Paiement prévu", "reference": conf, "lignes": [
        ("À", f"{p['beneficiaire']['nom']} ({p['beneficiaire']['numero_reference']})"), ("De", libelle(p["source"])),
        ("Montant", argent(p["montant"])), ("Date", "Aujourd'hui" if immediat else p["date"].strftime("%d/%m/%Y"))],
        "note": None if immediat else "Le paiement sera fait à cette date si les fonds sont suffisants. Vous pouvez l'annuler d'ici là."}


def traiter_echeances(client_id):
    """Paiements prévus arrivés à échéance : effectués, ou échoués si les fonds manquent."""
    for p in db.tous("SELECT id FROM paiements_factures WHERE client_id = %s AND statut = 'PREVU' AND date_prevue <= CURDATE()",
                     (client_id,)):
        base = db.get_db()
        with base.cursor() as cur:
            cur.execute("SELECT * FROM paiements_factures WHERE id = %s AND statut = 'PREVU' FOR UPDATE", (p["id"],))
            ligne = cur.fetchone()
            if not ligne:
                base.rollback()
                continue
            try:
                src = _verrouiller(cur, [ligne["compte_id"]])[ligne["compte_id"]]
                _appliquer(cur, src, ligne["montant"], True, "FACTURE", f"Paiement de facture, {ligne['fournisseur_nom']}",
                           ligne["confirmation"])
                statut = "EFFECTUE"
            except ErreurMetier:
                statut = "ECHOUE"
            cur.execute("UPDATE paiements_factures SET statut = %s, date_traitement = NOW() WHERE id = %s", (statut, ligne["id"]))
            base.commit()


def paiements(client_id):
    return db.tous("SELECT p.*, c.numero, c.surnom, c.type AS compte_type FROM paiements_factures p "
                   "JOIN comptes_bancaires c ON c.id = p.compte_id WHERE p.client_id = %s "
                   "ORDER BY (p.statut = 'PREVU') DESC, p.date_prevue DESC, p.id DESC LIMIT 100", (client_id,))


def annuler_paiement(client, pid):
    if not db.ecrire("UPDATE paiements_factures SET statut = 'ANNULE', date_traitement = NOW() "
                     "WHERE id = %s AND client_id = %s AND statut = 'PREVU'", (pid, client["id"])):
        raise ErreurMetier("Ce paiement ne peut plus être annulé.")


# ---------- Dépôt mobile de chèque ----------

SIGNATURES_IMAGE = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF")   # JPEG, PNG, WEBP
IMAGE_MAX = 10 * 1024 * 1024


def _verifier_image(fichier, champ, face):
    if fichier is None or not fichier.filename:
        raise ErreurMetier(f"Ajoutez la photo du {face} du chèque.", champ)
    debut = fichier.stream.read(16)
    fichier.stream.seek(0, os.SEEK_END)
    taille = fichier.stream.tell()
    fichier.stream.seek(0)
    heic = debut[4:8] == b"ftyp" and debut[8:12] in (b"heic", b"heix", b"mif1", b"heim")
    if not (debut.startswith(SIGNATURES_IMAGE) or heic):
        raise ErreurMetier(f"La photo du {face} doit être une image (JPEG, PNG, HEIC ou WEBP).", champ)
    if taille > IMAGE_MAX:
        raise ErreurMetier(f"La photo du {face} dépasse 10 Mo.", champ)


def preparer_cheque(client, form, fichiers=None):
    dest = _compte_ouvert(client["id"], form.get("compte"), "compte", ("CHEQUES", "EPARGNE"),
                          "Choisissez le compte chèques ou épargne où déposer le chèque.")
    m = montant(form.get("montant"), maxi=CHEQUE_MAX)
    emetteur = re.sub(r"\s+", " ", form.get("emetteur") or "").strip()
    if not 2 <= len(emetteur) <= 80:
        raise ErreurMetier("Indiquez qui a fait le chèque (nom inscrit sur le chèque).", "emetteur")
    numero = (form.get("numero") or "").strip().lstrip("0") or "0"
    if not re.fullmatch(r"\d{1,8}", numero) or numero == "0":
        raise ErreurMetier("Le numéro du chèque est imprimé en haut à droite (1 à 8 chiffres).", "numero")
    quand = _date(form.get("date_cheque"), "date_cheque")
    if quand > date.today():
        raise ErreurMetier("Un chèque postdaté ne peut pas être déposé avant sa date.", "date_cheque")
    if quand < date.today() - timedelta(days=182):
        raise ErreurMetier("Ce chèque a plus de 6 mois : il est périmé.", "date_cheque")
    if db.un("SELECT 1 AS x FROM depots_cheques WHERE client_id = %s AND emetteur_cle = %s AND numero_cheque = %s",
             (client["id"], emetteur.lower(), numero)):
        raise ErreurMetier("Ce chèque a déjà été déposé.", "numero")
    deja = db.un("SELECT COALESCE(SUM(montant), 0) AS total FROM depots_cheques WHERE client_id = %s "
                 "AND date_depot > NOW() - INTERVAL 1 DAY", (client["id"],))["total"]
    if deja + m > CHEQUE_PAR_JOUR:
        raise ErreurMetier(f"Limite de {argent(CHEQUE_PAR_JOUR)} de chèques par 24 heures : vous pouvez encore déposer "
                           f"{argent(max(CHEQUE_PAR_JOUR - deja, 0))}.", "montant")
    if fichiers is not None:
        _verifier_image(fichiers.get("recto"), "recto", "recto")
        _verifier_image(fichiers.get("verso"), "verso", "verso")
    return {"compte": dest, "montant": m, "emetteur": emetteur, "numero": numero, "date_cheque": quand}


def executer_cheque(client, form):
    p = preparer_cheque(client, form)          # les photos ont été vérifiées à l'étape précédente
    ref = nouvelle_reference("CH")

    def faire(cur):
        c = _verrouiller(cur, [p["compte"]["id"]])[p["compte"]["id"]]
        try:
            cur.execute("INSERT INTO depots_cheques (reference, client_id, compte_id, emetteur, emetteur_cle, numero_cheque, "
                        "date_cheque, montant) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (ref, client["id"], c["id"], p["emetteur"], p["emetteur"].lower(), p["numero"], p["date_cheque"], p["montant"]))
        except pymysql.err.IntegrityError:
            raise ErreurMetier("Ce chèque a déjà été déposé.", "numero")
        _appliquer(cur, c, p["montant"], False, "DEPOT_CHEQUE", f"Dépôt mobile, chèque n° {p['numero']} de {p['emetteur']}", ref)
    _transaction(faire)
    return {"titre": "Chèque déposé", "reference": ref, "lignes": [
        ("Dans", libelle(p["compte"])), ("Montant", argent(p["montant"])), ("Chèque", f"n° {p['numero']}, {p['emetteur']}")],
        "note": "Gardez le chèque papier 30 jours, puis détruisez-le. Ne le déposez pas une deuxième fois."}


def depots_cheques(client_id):
    return db.tous("SELECT d.*, c.numero AS compte_numero, c.surnom, c.type AS compte_type FROM depots_cheques d "
                   "JOIN comptes_bancaires c ON c.id = d.compte_id WHERE d.client_id = %s ORDER BY d.date_depot DESC LIMIT 20",
                   (client_id,))


# ---------- Cartes : verrouillage, achats et retraits de démonstration ----------

def basculer_verrou_carte(client, compte_id):
    c = _compte_ouvert(client["id"], compte_id, None, ("CREDIT",), "Carte introuvable.")
    db.ecrire("UPDATE comptes_bancaires SET verrouille = NOT verrouille WHERE id = %s", (c["id"],))
    return not c["verrouille"]


def achat_demo(client, compte_id, marchand, valeur):
    c = _compte_ouvert(client["id"], compte_id, None, ("CREDIT",), "Carte introuvable.")
    if marchand not in MARCHANDS:
        raise ErreurMetier("Choisissez un commerçant.", "marchand")
    m = montant(valeur)
    ref = nouvelle_reference("AC")
    _transaction(lambda cur: _appliquer(cur, _verrouiller(cur, [c["id"]])[c["id"]], m, True, "ACHAT", marchand, ref))
    return m


def retrait_demo(client, compte_id, valeur):
    c = _compte_ouvert(client["id"], compte_id, None, ("CHEQUES", "EPARGNE"), "Compte introuvable.")
    if client["carte_verrouillee"]:
        raise ErreurMetier("Votre carte client est verrouillée : déverrouillez-la dans Paramètres.", "montant")
    m = montant(valeur, maxi=RETRAIT_MAX)
    if m % 20:
        raise ErreurMetier("Les guichets automatiques remettent des billets de 20 $ : choisissez un multiple de 20.", "montant")
    ref = nouvelle_reference("GA")
    _transaction(lambda cur: _appliquer(cur, _verrouiller(cur, [c["id"]])[c["id"]], m, True, "RETRAIT",
                                        "Retrait au guichet automatique", ref))
    return m
