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
