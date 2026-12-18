-- MiniBanque : schéma de la base (idempotent).
-- Exécuté automatiquement par MySQL au premier démarrage
-- (monté dans /docker-entrypoint-initdb.d).

CREATE TABLE IF NOT EXISTS comptes (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  numero        VARCHAR(20)   NOT NULL UNIQUE,
  titulaire     VARCHAR(100)  NOT NULL,
  solde         DECIMAL(12,2) NOT NULL DEFAULT 0 CHECK (solde >= 0),
  date_creation DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS transactions (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  compte_id   INT           NOT NULL,
  type        ENUM('DEPOT','RETRAIT','VIREMENT_EMIS','VIREMENT_RECU') NOT NULL,
  montant     DECIMAL(12,2) NOT NULL CHECK (montant > 0),
  solde_apres DECIMAL(12,2) NOT NULL,
  libelle     VARCHAR(120)  NULL,
  date_op     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (compte_id) REFERENCES comptes(id) ON DELETE CASCADE,
  INDEX idx_tx_compte_date (compte_id, date_op),
  INDEX idx_tx_date (date_op)
);

-- Profil de l'agent affiché dans l'en-tête (une seule ligne, id = 1).
-- Stocké en base pour que tous les pods affichent le même profil.
CREATE TABLE IF NOT EXISTS profil (
  id        TINYINT      PRIMARY KEY,
  prenom    VARCHAR(50)  NOT NULL,
  nom       VARCHAR(50)  NOT NULL DEFAULT '',
  courriel  VARCHAR(120) NOT NULL DEFAULT '',
  telephone VARCHAR(30)  NOT NULL DEFAULT '',
  guichet   VARCHAR(80)  NOT NULL DEFAULT 'Guichet MiniBanque',
  couleur   VARCHAR(20)  NOT NULL DEFAULT 'rouge',
  date_maj  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

INSERT IGNORE INTO profil (id, prenom) VALUES (1, 'Agent');

-- Authentification des agents (mot de passe + double authentification).
-- L'application crée aussi ces tables si la base existait déjà (voir app/auth.py).
CREATE TABLE IF NOT EXISTS utilisateurs (
  id                  INT AUTO_INCREMENT PRIMARY KEY,
  identifiant         VARCHAR(50)  NOT NULL UNIQUE,
  mot_de_passe        VARCHAR(255) NOT NULL,      -- haché (scrypt), jamais en clair
  totp_secret         VARCHAR(255) NULL,          -- secret de l'application d'authentification, chiffré
  totp_attente        VARCHAR(255) NULL,          -- secret en cours d'activation, chiffré
  totp_dernier_pas    BIGINT       NOT NULL DEFAULT 0,   -- anti-rejeu : un code ne sert qu'une fois
  jeton_session       CHAR(32)     NOT NULL,      -- changé avec le mot de passe : ferme les autres sessions
  echecs              INT          NOT NULL DEFAULT 0,
  verrou_jusqua       DATETIME     NULL,
  derniere_connexion  DATETIME     NULL,
  date_creation       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Clés d'accès WebAuthn (Face ID, Touch ID, empreinte, Windows Hello) : seule la clé publique est stockée.
CREATE TABLE IF NOT EXISTS cles_acces (
  id                   INT AUTO_INCREMENT PRIMARY KEY,
  utilisateur_id       INT            NOT NULL,
  credential_id        VARBINARY(255) NOT NULL UNIQUE,
  cle_publique         BLOB           NOT NULL,
  compteur             BIGINT         NOT NULL DEFAULT 0,
  nom                  VARCHAR(60)    NOT NULL,
  date_creation        DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP,
  derniere_utilisation DATETIME       NULL,
  FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id) ON DELETE CASCADE
);

-- Journal de sécurité (connexions, échecs, blocages, changements).
CREATE TABLE IF NOT EXISTS journal_securite (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  utilisateur_id INT          NULL,
  evenement      VARCHAR(40)  NOT NULL,
  detail         VARCHAR(120) NOT NULL DEFAULT '',
  adresse_ip     VARCHAR(45)  NOT NULL DEFAULT '',
  date_evt       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_journal_util (utilisateur_id, date_evt),
  FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id) ON DELETE CASCADE
);
