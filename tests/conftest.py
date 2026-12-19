"""Configuration des tests : une base MySQL de test, jamais la vraie.

Variables (valeurs par défaut pour un MySQL local) : TEST_DB_HOST, TEST_DB_PORT, TEST_DB_USER,
TEST_DB_PASSWORD, TEST_DB_NAME. Toutes les tables de la base de test sont supprimées au début.
"""
import os
import sys

import pymysql
import pytest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "app"))

os.environ.update(
    DB_HOST=os.environ.get("TEST_DB_HOST", "127.0.0.1"),
    DB_PORT=os.environ.get("TEST_DB_PORT", "3306"),
    DB_USER=os.environ.get("TEST_DB_USER", "minibanque"),
    DB_PASSWORD=os.environ.get("TEST_DB_PASSWORD", "test"),
    DB_NAME=os.environ.get("TEST_DB_NAME", "minibanque_test"),
    SECRET_KEY="cle-de-test-uniquement",
    AFFICHER_CODE_COURRIEL="1",
    INSCRIPTIONS_PAR_HEURE="0",          # pas de limite pendant les tests (sauf le test dédié)
)
os.environ.pop("DEMO_COURRIEL", None)


@pytest.fixture(scope="session", autouse=True)
def base_propre():
    cx = pymysql.connect(host=os.environ["DB_HOST"], port=int(os.environ["DB_PORT"]), user=os.environ["DB_USER"],
                         password=os.environ["DB_PASSWORD"], database=os.environ["DB_NAME"])
    with cx.cursor() as cur:
        cur.execute("SET FOREIGN_KEY_CHECKS = 0")
        cur.execute("SHOW TABLES")
        for (table,) in cur.fetchall():
            cur.execute(f"DROP TABLE `{table}`")
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")
    cx.commit()
    cx.close()


@pytest.fixture(scope="session")
def appli(base_propre):
    import app as module
    module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return module.app
