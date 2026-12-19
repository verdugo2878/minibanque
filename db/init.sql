-- MiniBanque 2.0 : schéma de la banque en ligne (idempotent).
-- Exécuté par MySQL au premier démarrage (monté dans /docker-entrypoint-initdb.d).
-- L'application crée aussi ces tables au démarrage si la base existait déjà (app/db.py).
-- Les tables de la version 1 (comptes, transactions, profil, utilisateurs...) ne sont plus utilisées.

-- Clients de la banque en ligne
CREATE TABLE IF NOT EXISTS clients (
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
  courriel_verifie    TINYINT(1)   NOT NULL DEFAULT 0,   -- 1 une fois le code reçu par courriel saisi
  code_courriel       VARCHAR(255) NULL,                 -- code de vérification (haché)
  code_courriel_exp   DATETIME     NULL,
  code_courriel_essais INT         NOT NULL DEFAULT 0,
  date_creation       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Comptes chèques, comptes d'épargne et cartes de crédit
CREATE TABLE IF NOT EXISTS comptes_bancaires (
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
  interets_courus DECIMAL(14,6) NOT NULL DEFAULT 0,   -- intérêts du mois en cours, versés le 1er du mois
  maj_interets   DATE          NULL,                  -- dernier jour pour lequel les intérêts sont comptés
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
  INDEX idx_comptes_client (client_id, statut)
);

-- Mouvements (relevé). Pour une carte de crédit, le solde est le montant dû.
CREATE TABLE IF NOT EXISTS mouvements (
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
);

CREATE TABLE IF NOT EXISTS contacts_interac (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  client_id  INT          NOT NULL,
  nom        VARCHAR(80)  NOT NULL,
  courriel   VARCHAR(120) NOT NULL,
  date_ajout DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_contact (client_id, courriel),
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS virements_interac (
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
);

-- Fournisseurs ajoutés par le client (Hydro-Québec, Vidéotron...)
CREATE TABLE IF NOT EXISTS beneficiaires (
  id               INT AUTO_INCREMENT PRIMARY KEY,
  client_id        INT          NOT NULL,
  fournisseur      VARCHAR(20)  NOT NULL,
  numero_reference VARCHAR(30)  NOT NULL,
  surnom           VARCHAR(40)  NOT NULL DEFAULT '',
  date_ajout       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_beneficiaire (client_id, fournisseur, numero_reference),
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS paiements_factures (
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
);

CREATE TABLE IF NOT EXISTS depots_cheques (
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
);

-- Clés d'accès (Face ID, Touch ID, empreinte, Windows Hello) : clé publique seulement
CREATE TABLE IF NOT EXISTS cles_acces_clients (
  id                   INT AUTO_INCREMENT PRIMARY KEY,
  client_id            INT            NOT NULL,
  credential_id        VARBINARY(255) NOT NULL UNIQUE,
  cle_publique         BLOB           NOT NULL,
  compteur             BIGINT         NOT NULL DEFAULT 0,
  nom                  VARCHAR(60)    NOT NULL,
  date_creation        DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP,
  derniere_utilisation DATETIME       NULL,
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS journal_connexions (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  client_id   INT          NULL,
  evenement   VARCHAR(40)  NOT NULL,
  detail      VARCHAR(140) NOT NULL DEFAULT '',
  adresse_ip  VARCHAR(45)  NOT NULL DEFAULT '',
  date_evt    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_journal_client (client_id, date_evt),
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

-- Essais de connexion ratés, par client et par adresse IP (blocage 15 min après 5 échecs depuis la même adresse)
CREATE TABLE IF NOT EXISTS tentatives_connexion (
  client_id     INT         NOT NULL,
  adresse_ip    VARCHAR(45) NOT NULL,
  echecs        INT         NOT NULL DEFAULT 0,
  verrou_jusqua DATETIME    NULL,
  PRIMARY KEY (client_id, adresse_ip),
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

-- Opérations d'argent déjà lancées : un jeton ne sert qu'une fois (pas d'exécution en double)
CREATE TABLE IF NOT EXISTS jetons_operation (
  jeton     CHAR(16) NOT NULL PRIMARY KEY,
  client_id INT      NOT NULL,
  date_op   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
