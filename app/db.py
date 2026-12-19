"""Accès à la base MySQL de MiniBanque (version 2 : banque en ligne pour les clients).

Une connexion par requête HTTP. Toute opération qui touche un solde s'exécute dans une
transaction SQL avec un verrou SELECT ... FOR UPDATE sur les comptes concernés (voir banque.py).

Les tables de la version 2 portent des noms nouveaux : une base de la version 1 peut être
réutilisée telle quelle, ses anciennes tables sont simplement ignorées.
"""
import os

import pymysql
from flask import g


class ErreurMetier(Exception):
    """Règle de gestion non respectée. `champ` = champ du formulaire à signaler."""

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
    if "db" not in g:
        g.db = pymysql.connect(**_config())
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def ping():
    try:
        with get_db().cursor() as cur:
            cur.execute("SELECT 1")
        return True
    except pymysql.MySQLError:
        return False


# ---------- Petites aides ----------

def un(sql, params=()):
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def tous(sql, params=()):
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def ecrire(sql, params=()):
    base = get_db()
    try:
        with base.cursor() as cur:
            cur.execute(sql, params)
            n = cur.rowcount
        base.commit()
        return n
    except Exception:
        base.rollback()
        raise


# ---------- Schéma ----------

SCHEMA = [
    # Clients de la banque en ligne
    """CREATE TABLE IF NOT EXISTS clients (
      id                  INT AUTO_INCREMENT PRIMARY KEY,
      prenom              VARCHAR(50)  NOT NULL,
      nom                 VARCHAR(50)  NOT NULL,
      courriel            VARCHAR(120) NOT NULL UNIQUE,
      telephone           VARCHAR(30)  NOT NULL DEFAULT '',
      date_naissance      DATE         NOT NULL,
      numero_carte        CHAR(16)     NOT NULL UNIQUE,
      mot_de_passe        VARCHAR(255) NOT NULL,
      double_facteur      TINYINT(1)   NOT NULL DEFAULT 0,
      totp_secret         VARCHAR(255) NULL,
      totp_attente        VARCHAR(255) NULL,
      totp_dernier_pas    BIGINT       NOT NULL DEFAULT 0,
      jeton_session       CHAR(32)     NOT NULL,
      echecs              INT          NOT NULL DEFAULT 0,
      verrou_jusqua       DATETIME     NULL,
      derniere_connexion  DATETIME     NULL,
      autodepot_compte_id INT          NULL,
      carte_verrouillee   TINYINT(1)   NOT NULL DEFAULT 0,
      courriel_verifie    TINYINT(1)   NOT NULL DEFAULT 0,
      code_courriel       VARCHAR(255) NULL,
      code_courriel_exp   DATETIME     NULL,
      code_courriel_essais INT         NOT NULL DEFAULT 0,
      date_creation       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    # Comptes chèques, comptes d'épargne et cartes de crédit
    """CREATE TABLE IF NOT EXISTS comptes_bancaires (
      id             INT AUTO_INCREMENT PRIMARY KEY,
      client_id      INT           NOT NULL,
      type           ENUM('CHEQUES','EPARGNE','CREDIT') NOT NULL,
      produit        VARCHAR(60)   NOT NULL,
      surnom         VARCHAR(40)   NOT NULL DEFAULT '',
      numero         VARCHAR(20)   NOT NULL UNIQUE,
      solde          DECIMAL(12,2) NOT NULL DEFAULT 0 CHECK (solde >= 0),
      limite_credit  DECIMAL(12,2) NULL,
      taux           DECIMAL(5,2)  NOT NULL DEFAULT 0,
      verrouille     TINYINT(1)    NOT NULL DEFAULT 0,
      statut         ENUM('OUVERT','FERME') NOT NULL DEFAULT 'OUVERT',
      date_ouverture DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
      date_fermeture DATETIME      NULL,
      interets_courus DECIMAL(14,6) NOT NULL DEFAULT 0,
      maj_interets   DATE          NULL,
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
      INDEX idx_comptes_client (client_id, statut)
    )""",
    # Mouvements (relevé). Pour une carte de crédit, le solde est le montant dû.
    """CREATE TABLE IF NOT EXISTS mouvements (
      id          INT AUTO_INCREMENT PRIMARY KEY,
      compte_id   INT           NOT NULL,
      sens        ENUM('C','D') NOT NULL,
      type        VARCHAR(20)   NOT NULL,
      description VARCHAR(140)  NOT NULL,
      montant     DECIMAL(12,2) NOT NULL CHECK (montant > 0),
      solde_apres DECIMAL(12,2) NOT NULL,
      reference   VARCHAR(30)   NOT NULL DEFAULT '',
      date_op     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
      FOREIGN KEY (compte_id) REFERENCES comptes_bancaires(id) ON DELETE CASCADE,
      INDEX idx_mvt_compte_date (compte_id, date_op),
      INDEX idx_mvt_reference (reference)
    )""",
    """CREATE TABLE IF NOT EXISTS contacts_interac (
      id         INT AUTO_INCREMENT PRIMARY KEY,
      client_id  INT          NOT NULL,
      nom        VARCHAR(80)  NOT NULL,
      courriel   VARCHAR(120) NOT NULL,
      date_ajout DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uq_contact (client_id, courriel),
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS virements_interac (
      id                    INT AUTO_INCREMENT PRIMARY KEY,
      reference             CHAR(10)      NOT NULL UNIQUE,
      expediteur_id         INT           NOT NULL,
      compte_source_id      INT           NOT NULL,
      destinataire_nom      VARCHAR(80)   NOT NULL,
      destinataire_courriel VARCHAR(120)  NOT NULL,
      montant               DECIMAL(12,2) NOT NULL CHECK (montant > 0),
      message               VARCHAR(250)  NOT NULL DEFAULT '',
      question              VARCHAR(100)  NULL,
      reponse_hache         VARCHAR(255)  NULL,
      statut                ENUM('EN_ATTENTE','DEPOSE','ANNULE','REFUSE','EXPIRE') NOT NULL DEFAULT 'EN_ATTENTE',
      tentatives            INT           NOT NULL DEFAULT 0,
      compte_depot_id       INT           NULL,
      date_envoi            DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
      date_expiration       DATETIME      NOT NULL,
      date_traitement       DATETIME      NULL,
      FOREIGN KEY (expediteur_id) REFERENCES clients(id) ON DELETE CASCADE,
      INDEX idx_interac_dest (destinataire_courriel, statut),
      INDEX idx_interac_exp (expediteur_id, date_envoi)
    )""",
    # Fournisseurs ajoutés par le client (Hydro-Québec, Vidéotron...)
    """CREATE TABLE IF NOT EXISTS beneficiaires (
      id               INT AUTO_INCREMENT PRIMARY KEY,
      client_id        INT          NOT NULL,
      fournisseur      VARCHAR(20)  NOT NULL,
      numero_reference VARCHAR(30)  NOT NULL,
      surnom           VARCHAR(40)  NOT NULL DEFAULT '',
      date_ajout       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uq_beneficiaire (client_id, fournisseur, numero_reference),
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS paiements_factures (
      id               INT AUTO_INCREMENT PRIMARY KEY,
      confirmation     CHAR(10)      NOT NULL UNIQUE,
      client_id        INT           NOT NULL,
      beneficiaire_id  INT           NULL,
      fournisseur_nom  VARCHAR(80)   NOT NULL,
      numero_reference VARCHAR(30)   NOT NULL,
      compte_id        INT           NOT NULL,
      montant          DECIMAL(12,2) NOT NULL CHECK (montant > 0),
      date_prevue      DATE          NOT NULL,
      statut           ENUM('EFFECTUE','PREVU','ANNULE','ECHOUE') NOT NULL,
      date_creation    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
      date_traitement  DATETIME      NULL,
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
      FOREIGN KEY (beneficiaire_id) REFERENCES beneficiaires(id) ON DELETE SET NULL,
      INDEX idx_factures_echeance (statut, date_prevue)
    )""",
    """CREATE TABLE IF NOT EXISTS depots_cheques (
      id            INT AUTO_INCREMENT PRIMARY KEY,
      reference     CHAR(10)      NOT NULL UNIQUE,
      client_id     INT           NOT NULL,
      compte_id     INT           NOT NULL,
      emetteur      VARCHAR(80)   NOT NULL,
      emetteur_cle  VARCHAR(80)   NOT NULL,
      numero_cheque VARCHAR(10)   NOT NULL,
      date_cheque   DATE          NOT NULL,
      montant       DECIMAL(12,2) NOT NULL CHECK (montant > 0),
      date_depot    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
      UNIQUE KEY uq_cheque (client_id, emetteur_cle, numero_cheque),
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
    # Clés d'accès (Face ID, Touch ID, empreinte, Windows Hello) : clé publique seulement
    """CREATE TABLE IF NOT EXISTS cles_acces_clients (
      id                   INT AUTO_INCREMENT PRIMARY KEY,
      client_id            INT            NOT NULL,
      credential_id        VARBINARY(255) NOT NULL UNIQUE,
      cle_publique         BLOB           NOT NULL,
      compteur             BIGINT         NOT NULL DEFAULT 0,
      nom                  VARCHAR(60)    NOT NULL,
      date_creation        DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP,
      derniere_utilisation DATETIME       NULL,
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS journal_connexions (
      id          INT AUTO_INCREMENT PRIMARY KEY,
      client_id   INT          NULL,
      evenement   VARCHAR(40)  NOT NULL,
      detail      VARCHAR(140) NOT NULL DEFAULT '',
      adresse_ip  VARCHAR(45)  NOT NULL DEFAULT '',
      date_evt    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
      INDEX idx_journal_client (client_id, date_evt),
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
    # Blocage des essais de connexion par client ET par adresse IP : un inconnu ne peut pas verrouiller
    # le compte d'un autre client depuis une autre adresse.
    """CREATE TABLE IF NOT EXISTS tentatives_connexion (
      client_id     INT         NOT NULL,
      adresse_ip    VARCHAR(45) NOT NULL,
      echecs        INT         NOT NULL DEFAULT 0,
      verrou_jusqua DATETIME    NULL,
      PRIMARY KEY (client_id, adresse_ip),
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
    # Jetons des opérations d'argent déjà lancées : empêche l'exécution en double (double clic, rejeu).
    """CREATE TABLE IF NOT EXISTS jetons_operation (
      jeton     CHAR(16) NOT NULL PRIMARY KEY,
      client_id INT      NOT NULL,
      date_op   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )""",
]

# Colonnes ajoutées après la 2.0 : ajoutées aussi aux bases qui existent déjà.
COLONNES = [
    ("clients", "courriel_verifie", "TINYINT(1) NOT NULL DEFAULT 0"),
    ("clients", "code_courriel", "VARCHAR(255) NULL"),
    ("clients", "code_courriel_exp", "DATETIME NULL"),
    ("clients", "code_courriel_essais", "INT NOT NULL DEFAULT 0"),
    ("comptes_bancaires", "interets_courus", "DECIMAL(14,6) NOT NULL DEFAULT 0"),
    ("comptes_bancaires", "maj_interets", "DATE NULL"),
]
_schema_ok = False


def assurer_schema():
    """Crée les tables au besoin (init.sql ne s'exécute qu'au tout premier démarrage de MySQL)."""
    global _schema_ok
    if _schema_ok:
        return
    base = get_db()
    with base.cursor() as cur:
        for sql in SCHEMA:
            cur.execute(sql)
        for table, colonne, definition in COLONNES:
            cur.execute("SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = %s AND COLUMN_NAME = %s", (table, colonne))
            if not cur.fetchone():
                try:
                    cur.execute(f"ALTER TABLE {table} ADD COLUMN {colonne} {definition}")
                except pymysql.err.OperationalError as e:     # un autre pod l'a ajoutée entre-temps
                    if e.args[0] != 1060:
                        raise
    base.commit()
    _schema_ok = True
