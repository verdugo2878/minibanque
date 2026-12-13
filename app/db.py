"""Accès à la base MySQL de MiniBanque.

Toute opération qui modifie un solde s'exécute dans une transaction SQL,
avec un verrou SELECT ... FOR UPDATE sur les comptes concernés : deux
retraits simultanés ne peuvent pas rendre un solde négatif.
"""
import os
import re
import uuid
from decimal import Decimal

import pymysql
from flask import g


class ErreurMetier(Exception):
    """Règle de gestion non respectée (montant invalide, solde insuffisant...).

    `champ` indique le champ de formulaire concerné, pour afficher l'erreur juste sous ce champ.
    """

    def __init__(self, message, champ=None):
        super().__init__(message)
        self.champ = champ


def _config():
    return dict(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        database=os.environ.get("DB_NAME", "minibanque"),
        user=os.environ.get("DB_USER", "minibanque"),
        password=os.environ.get("DB_PASSWORD", ""),
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
        connect_timeout=3,
        charset="utf8mb4",
    )


def get_db():
    """Une connexion par requête HTTP, fermée à la fin de la requête."""
    if "db" not in g:
        g.db = pymysql.connect(**_config())
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def ping():
    """True si la base répond (utilisé par /ready et l'indicateur de santé)."""
    try:
        with get_db().cursor() as cur:
            cur.execute("SELECT 1")
        return True
    except pymysql.MySQLError:
        return False


# ---------- Lecture ----------

def lister_comptes(tri="recent"):
    ordre = "solde DESC" if tri == "solde" else "date_creation DESC, id DESC"
    with get_db().cursor() as cur:
        cur.execute(f"SELECT * FROM comptes ORDER BY {ordre}")
        return cur.fetchall()


def rechercher_comptes(q="", tri="recent"):
    """Comptes dont le titulaire ou le numéro contient q (insensible à la casse)."""
    ordres = {"solde": "solde DESC", "nom": "titulaire ASC", "recent": "date_creation DESC, id DESC"}
    ordre = ordres.get(tri, ordres["recent"])
    motif = f"%{(q or '').strip()}%"
    with get_db().cursor() as cur:
        cur.execute(
            f"SELECT * FROM comptes WHERE titulaire LIKE %s OR numero LIKE %s ORDER BY {ordre}",
            (motif, motif),
        )
        return cur.fetchall()


def toutes_operations(types=None, limite=100):
    """Opérations de tous les comptes, filtrées par type si demandé."""
    sql = ("SELECT t.*, c.titulaire, c.numero FROM transactions t "
           "JOIN comptes c ON c.id = t.compte_id ")
    params = []
    if types:
        sql += "WHERE t.type IN (" + ", ".join(["%s"] * len(types)) + ") "
        params.extend(types)
    sql += "ORDER BY t.date_op DESC, t.id DESC LIMIT %s"
    params.append(limite)
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def get_compte(compte_id):
    with get_db().cursor() as cur:
        cur.execute("SELECT * FROM comptes WHERE id = %s", (compte_id,))
        return cur.fetchone()


def historique(compte_id, limite=50):
    with get_db().cursor() as cur:
        cur.execute(
            "SELECT * FROM transactions WHERE compte_id = %s "
            "ORDER BY date_op DESC, id DESC LIMIT %s",
            (compte_id, limite),
        )
        return cur.fetchall()


def operations_recentes(limite=5):
    with get_db().cursor() as cur:
        cur.execute(
            "SELECT t.*, c.titulaire, c.numero FROM transactions t "
            "JOIN comptes c ON c.id = t.compte_id "
            "ORDER BY t.date_op DESC, t.id DESC LIMIT %s",
            (limite,),
        )
        return cur.fetchall()


def activite_7_jours():
    """Sommes des crédits et des débits par jour sur les 7 derniers jours."""
    with get_db().cursor() as cur:
        cur.execute(
            "SELECT DATE(date_op) AS jour, "
            "SUM(CASE WHEN type IN ('DEPOT','VIREMENT_RECU') THEN montant ELSE 0 END) AS credits, "
            "SUM(CASE WHEN type IN ('RETRAIT','VIREMENT_EMIS') THEN montant ELSE 0 END) AS debits "
            "FROM transactions WHERE date_op >= CURDATE() - INTERVAL 6 DAY "
            "GROUP BY DATE(date_op)"
        )
        return {row["jour"]: row for row in cur.fetchall()}


def totaux_semaine():
    with get_db().cursor() as cur:
        cur.execute(
            "SELECT type, COALESCE(SUM(montant),0) AS total, COUNT(*) AS nb "
            "FROM transactions WHERE date_op >= CURDATE() - INTERVAL 6 DAY GROUP BY type"
        )
        return {row["type"]: row for row in cur.fetchall()}


# ---------- Profil de l'agent ----------

PROFIL_DEFAUT = {"id": 1, "prenom": "Agent", "nom": "", "courriel": "", "telephone": "",
                 "guichet": "Guichet MiniBanque", "couleur": "rouge"}
COULEURS_PROFIL = ("rouge", "bordeaux", "gris", "vert")
_schema_profil_ok = False


def _assurer_table_profil(cur):
    """Crée la table si la base date d'avant son ajout (init.sql ne tourne qu'une fois)."""
    global _schema_profil_ok
    if _schema_profil_ok:
        return
    cur.execute(
        "CREATE TABLE IF NOT EXISTS profil ("
        " id TINYINT PRIMARY KEY, prenom VARCHAR(50) NOT NULL, nom VARCHAR(50) NOT NULL DEFAULT '',"
        " courriel VARCHAR(120) NOT NULL DEFAULT '', telephone VARCHAR(30) NOT NULL DEFAULT '',"
        " guichet VARCHAR(80) NOT NULL DEFAULT 'Guichet MiniBanque', couleur VARCHAR(20) NOT NULL DEFAULT 'rouge',"
        " date_maj DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP)"
    )
    cur.execute("INSERT IGNORE INTO profil (id, prenom) VALUES (1, 'Agent')")
    get_db().commit()
    _schema_profil_ok = True


def get_profil():
    with get_db().cursor() as cur:
        _assurer_table_profil(cur)
        cur.execute("SELECT * FROM profil WHERE id = 1")
        return cur.fetchone() or dict(PROFIL_DEFAUT)


def valider_profil(donnees):
    """Nettoie et vérifie le formulaire ; lève ErreurMetier au premier problème."""
    p = {k: (donnees.get(k) or "").strip() for k in ("prenom", "nom", "courriel", "telephone", "guichet", "couleur")}
    if not p["prenom"]:
        raise ErreurMetier("Le prénom est obligatoire.", "prenom")
    limites = {"prenom": 50, "nom": 50, "courriel": 120, "telephone": 30, "guichet": 80}
    noms = {"prenom": "prénom", "nom": "nom", "courriel": "courriel", "telephone": "téléphone", "guichet": "guichet"}
    for champ, maxi in limites.items():
        if len(p[champ]) > maxi:
            raise ErreurMetier(f"Le champ {noms[champ]} dépasse {maxi} caractères.", champ)
    if p["courriel"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", p["courriel"]):
        raise ErreurMetier("Adresse courriel invalide.", "courriel")
    if p["telephone"] and not re.fullmatch(r"[0-9+()\-.\s]{6,30}", p["telephone"]):
        raise ErreurMetier("Numéro de téléphone invalide.", "telephone")
    if p["couleur"] not in COULEURS_PROFIL:
        p["couleur"] = "rouge"
    p["guichet"] = p["guichet"] or "Guichet MiniBanque"
    return p


def modifier_profil(donnees):
    p = valider_profil(donnees)
    db = get_db()
    try:
        with db.cursor() as cur:
            _assurer_table_profil(cur)
            cur.execute(
                "UPDATE profil SET prenom=%s, nom=%s, courriel=%s, telephone=%s, guichet=%s, couleur=%s WHERE id = 1",
                (p["prenom"], p["nom"], p["courriel"], p["telephone"], p["guichet"], p["couleur"]),
            )
        db.commit()
        return p
    except Exception:
        db.rollback()
        raise


# ---------- Écriture ----------

def _montant(valeur):
    """Convertit '1 200,50' ou '1200.5' en Decimal strictement positif."""
    texte = str(valeur or "").replace(" ", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        montant = Decimal(texte).quantize(Decimal("0.01"))
    except Exception:
        raise ErreurMetier("Montant invalide : saisissez un nombre, par exemple 125,50.", "montant")
    if montant <= 0:
        raise ErreurMetier("Le montant doit être strictement positif.", "montant")
    if montant >= Decimal("10000000000"):
        raise ErreurMetier("Montant trop élevé.", "montant")
    return montant


def creer_compte(titulaire, solde_initial):
    titulaire = (titulaire or "").strip()
    if not titulaire:
        raise ErreurMetier("Le nom du titulaire est obligatoire.", "titulaire")
    if len(titulaire) > 100:
        raise ErreurMetier("Le nom du titulaire dépasse 100 caractères.", "titulaire")
    if str(solde_initial or "").strip() in ("", "0", "0,00", "0.00"):
        solde = Decimal("0.00")
    else:
        try:
            solde = _montant(solde_initial)
        except ErreurMetier as e:
            raise ErreurMetier(str(e), "solde") from None

    db = get_db()
    try:
        with db.cursor() as cur:
            # Numéro temporaire unique, remplacé par MB-000123 une fois l'id connu.
            cur.execute(
                "INSERT INTO comptes (numero, titulaire, solde) VALUES (%s, %s, %s)",
                ("TMP-" + uuid.uuid4().hex[:16], titulaire, solde),
            )
            compte_id = cur.lastrowid
            numero = f"MB-{compte_id:06d}"
            cur.execute("UPDATE comptes SET numero = %s WHERE id = %s", (numero, compte_id))
            if solde > 0:
                cur.execute(
                    "INSERT INTO transactions (compte_id, type, montant, solde_apres, libelle) "
                    "VALUES (%s, 'DEPOT', %s, %s, 'Dépôt initial')",
                    (compte_id, solde, solde),
                )
        db.commit()
        return compte_id, numero
    except Exception:
        db.rollback()
        raise


def supprimer_compte(compte_id):
    db = get_db()
    with db.cursor() as cur:
        cur.execute("DELETE FROM comptes WHERE id = %s", (compte_id,))
        supprime = cur.rowcount == 1
    db.commit()
    return supprime


def _verrouiller(cur, compte_id):
    cur.execute("SELECT * FROM comptes WHERE id = %s FOR UPDATE", (compte_id,))
    compte = cur.fetchone()
    if compte is None:
        raise ErreurMetier("Compte introuvable.")
    return compte


def deposer(compte_id, montant):
    montant = _montant(montant)
    db = get_db()
    try:
        with db.cursor() as cur:
            compte = _verrouiller(cur, compte_id)
            nouveau = compte["solde"] + montant
            cur.execute("UPDATE comptes SET solde = %s WHERE id = %s", (nouveau, compte_id))
            cur.execute(
                "INSERT INTO transactions (compte_id, type, montant, solde_apres, libelle) "
                "VALUES (%s, 'DEPOT', %s, %s, 'Dépôt au guichet')",
                (compte_id, montant, nouveau),
            )
        db.commit()
        return montant
    except Exception:
        db.rollback()
        raise


def retirer(compte_id, montant):
    montant = _montant(montant)
    db = get_db()
    try:
        with db.cursor() as cur:
            compte = _verrouiller(cur, compte_id)
            if montant > compte["solde"]:
                raise ErreurMetier("Solde insuffisant : le retrait dépasse le solde disponible.", "montant")
            nouveau = compte["solde"] - montant
            cur.execute("UPDATE comptes SET solde = %s WHERE id = %s", (nouveau, compte_id))
            cur.execute(
                "INSERT INTO transactions (compte_id, type, montant, solde_apres, libelle) "
                "VALUES (%s, 'RETRAIT', %s, %s, 'Retrait')",
                (compte_id, montant, nouveau),
            )
        db.commit()
        return montant
    except Exception:
        db.rollback()
        raise


def virer(source_id, destination_id, montant):
    """Débit et crédit dans une seule transaction : tout ou rien."""
    montant = _montant(montant)
    try:
        source_id, destination_id = int(source_id), int(destination_id)
    except (TypeError, ValueError):
        raise ErreurMetier("Compte destinataire invalide.", "destination")
    if source_id == destination_id:
        raise ErreurMetier("Le compte destinataire doit être différent du compte source.", "destination")
    db = get_db()
    try:
        with db.cursor() as cur:
            # Verrouillage toujours dans le même ordre (id croissant) pour éviter les interblocages.
            premier, second = sorted((int(source_id), int(destination_id)))
            comptes = {premier: _verrouiller(cur, premier), second: _verrouiller(cur, second)}
            source, dest = comptes[int(source_id)], comptes[int(destination_id)]
            if montant > source["solde"]:
                raise ErreurMetier("Solde insuffisant pour ce virement.", "montant")
            solde_src = source["solde"] - montant
            solde_dst = dest["solde"] + montant
            cur.execute("UPDATE comptes SET solde = %s WHERE id = %s", (solde_src, source["id"]))
            cur.execute("UPDATE comptes SET solde = %s WHERE id = %s", (solde_dst, dest["id"]))
            cur.execute(
                "INSERT INTO transactions (compte_id, type, montant, solde_apres, libelle) "
                "VALUES (%s, 'VIREMENT_EMIS', %s, %s, %s)",
                (source["id"], montant, solde_src, f"Vers {dest['titulaire']}"[:120]),
            )
            cur.execute(
                "INSERT INTO transactions (compte_id, type, montant, solde_apres, libelle) "
                "VALUES (%s, 'VIREMENT_RECU', %s, %s, %s)",
                (dest["id"], montant, solde_dst, f"De {source['titulaire']}"[:120]),
            )
        db.commit()
        return montant
    except Exception:
        db.rollback()
        raise
