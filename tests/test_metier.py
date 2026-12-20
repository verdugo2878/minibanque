"""Tests des règles de gestion de MiniBanque (aucun navigateur : Flask + MySQL de test).

Lancer : pytest tests/   (voir conftest.py pour la base de test)
"""
import re
import subprocess
import sys
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

import pytest

import os
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MDP = "Tester2026!"


def client_depuis(appli, ip):
    """Client de test dont les requêtes viennent de l'adresse IP donnée."""
    c = appli.test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    return c


@pytest.fixture
def ctx(appli):
    with appli.test_request_context():
        import db
        db.assurer_schema()
        yield


def nouveau_client(verifie=True, bonus="1000"):
    import auth
    import db
    courriel = f"t{uuid.uuid4().hex[:10]}@exemple.ca"
    cid = auth.creer_client({"prenom": "Test", "nom": "Client", "courriel": courriel, "date_naissance": "1990-01-01",
                             "mot_de_passe": MDP, "confirmation": MDP, "conditions": "1"},
                            bonus=Decimal(bonus), verifie=verifie)
    return auth.get_client(cid)


def solde(compte_id):
    import db
    db.get_db().commit()          # nouvelle photo de la base : les autres connexions ont pu écrire entre-temps
    return db.un("SELECT solde FROM comptes_bancaires WHERE id = %s", (compte_id,))["solde"]


# ---------- Atomicité et concurrence ----------

def test_deux_retraits_simultanes_un_seul_passe(appli, ctx):
    import banque
    client = nouveau_client(bonus="100")
    cheques = banque.comptes(client["id"])[0]
    epargne_id = banque.ouvrir_compte(client, {"type": "EPARGNE"})
    resultats = []

    def virer():
        with appli.app_context():
            try:
                banque.executer_virement(client, {"source": str(cheques["id"]), "destination": str(epargne_id), "montant": "80"})
                resultats.append("ok")
            except Exception as e:
                resultats.append(type(e).__name__)

    fils = [threading.Thread(target=virer) for _ in range(2)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    assert sorted(resultats) == ["ErreurMetier", "ok"]
    assert solde(cheques["id"]) == Decimal("20.00")
    assert solde(epargne_id) == Decimal("80.00")


def test_virement_est_tout_ou_rien(ctx):
    import banque
    from db import ErreurMetier
    client = nouveau_client(bonus="50")
    cheques = banque.comptes(client["id"])[0]
    epargne_id = banque.ouvrir_compte(client, {"type": "EPARGNE"})
    with pytest.raises(ErreurMetier):
        banque.executer_virement(client, {"source": str(cheques["id"]), "destination": str(epargne_id), "montant": "51"})
    assert solde(cheques["id"]) == Decimal("50.00") and solde(epargne_id) == Decimal("0.00")


# ---------- Double envoi d'une opération ----------

def _jeton(html):
    return re.search(r'name="jeton" value="([0-9a-f]{16})"', html).group(1)


def test_confirmation_rejouee_ou_simultanee_ne_s_execute_qu_une_fois(appli, ctx):
    import banque
    client = nouveau_client(bonus="500")
    cheques = banque.comptes(client["id"])[0]
    epargne_id = banque.ouvrir_compte(client, {"type": "EPARGNE"})
    c = appli.test_client()
    assert c.post("/connexion", data={"identifiant": client["courriel"], "mot_de_passe": MDP}).status_code == 302
    page = c.post("/virements", data={"etape": "verifier", "source": cheques["id"], "destination": epargne_id,
                                      "montant": "100"})
    assert page.status_code == 200
    jeton = _jeton(page.get_data(as_text=True))
    cookie = c.get_cookie("minibanque_session").value
    codes = []

    def confirmer():
        autre = appli.test_client()
        autre.set_cookie("minibanque_session", cookie)
        r = autre.post("/virements", data={"etape": "confirmer", "jeton": jeton})
        codes.append(r.headers.get("Location", ""))

    fils = [threading.Thread(target=confirmer) for _ in range(3)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    assert sum(1 for loc in codes if loc.endswith("/recu")) == 1       # une seule exécution
    assert solde(cheques["id"]) == Decimal("400.00") and solde(epargne_id) == Decimal("100.00")
    # Et un rejeu plus tard avec le même cookie ne fait rien non plus.
    rejeu = appli.test_client()
    rejeu.set_cookie("minibanque_session", cookie)
    rejeu.post("/virements", data={"etape": "confirmer", "jeton": jeton})
    assert solde(cheques["id"]) == Decimal("400.00")


# ---------- Intérêts ----------

def _interets_attendus(depart, taux, debut, auj):
    """Même calcul que l'application, refait ici : intérêts courus par jour, versés le 1er du mois."""
    solde_, courus, depuis = depart, Decimal("0"), debut
    while depuis < auj.replace(day=1):
        fin = date(depuis.year + (depuis.month == 12), depuis.month % 12 + 1, 1)
        courus += solde_ * taux / 100 / 365 * (fin - depuis).days
        solde_ += courus.quantize(Decimal("0.01"), ROUND_HALF_UP)
        courus, depuis = Decimal("0"), fin
    return solde_


def _il_y_a_deux_mois():
    """Premier jour du mois d'il y a deux mois : deux mois complets d'intérêts à verser."""
    mois_dernier = date.today().replace(day=1) - timedelta(days=1)
    return (mois_dernier.replace(day=1) - timedelta(days=1)).replace(day=1)


def test_interets_epargne_verses_chaque_mois(ctx):
    import banque
    import db
    client = nouveau_client(bonus="2000")
    cheques = banque.comptes(client["id"])[0]
    epargne_id = banque.ouvrir_compte(client, {"type": "EPARGNE", "source": str(cheques["id"]), "depot": "1000"})
    debut = _il_y_a_deux_mois()
    db.ecrire("UPDATE comptes_bancaires SET date_ouverture = %s, maj_interets = NULL WHERE id = %s", (debut, epargne_id))
    banque.mettre_a_jour_interets(client["id"])
    attendu = _interets_attendus(Decimal("1000.00"), Decimal("1.25"), debut, date.today())
    assert solde(epargne_id) == attendu and attendu > Decimal("1000.00")
    lignes = db.tous("SELECT * FROM mouvements WHERE compte_id = %s AND type = 'INTERET'", (epargne_id,))
    assert len(lignes) == 2 and all(m["sens"] == "C" for m in lignes)
    banque.mettre_a_jour_interets(client["id"])          # idempotent : rien de plus le même jour
    assert solde(epargne_id) == attendu


def test_interets_carte_ajoutes_au_solde_du(ctx):
    import banque
    import db
    client = nouveau_client(bonus="100")
    carte_id = banque.ouvrir_compte(client, {"type": "CREDIT", "limite": "1000"})
    banque.achat_demo(client, carte_id, "IGA Chicoutimi", "500")
    debut = _il_y_a_deux_mois()
    db.ecrire("UPDATE comptes_bancaires SET date_ouverture = %s, maj_interets = %s WHERE id = %s", (debut, debut, carte_id))
    banque.mettre_a_jour_interets(client["id"])
    attendu = _interets_attendus(Decimal("500.00"), Decimal("20.99"), debut, date.today())
    assert solde(carte_id) == attendu and attendu > Decimal("500.00")
    assert all(m["sens"] == "D" for m in db.tous("SELECT sens FROM mouvements WHERE compte_id = %s AND type = 'INTERET'", (carte_id,)))


def test_pas_d_interets_sur_le_compte_cheques(ctx):
    import banque
    import db
    client = nouveau_client(bonus="1000")
    cheques = banque.comptes(client["id"])[0]
    db.ecrire("UPDATE comptes_bancaires SET date_ouverture = %s WHERE id = %s", (_il_y_a_deux_mois(), cheques["id"]))
    banque.mettre_a_jour_interets(client["id"])
    assert solde(cheques["id"]) == Decimal("1000.00")


# ---------- Courriel vérifié et Interac ----------

def test_courriel_non_verifie_ne_recoit_pas_d_interac(ctx):
    import banque
    from db import ErreurMetier
    expediteur = nouveau_client(bonus="500")
    victime = nouveau_client(verifie=False, bonus="0")
    banque.ajouter_contact(expediteur, "Destinataire", victime["courriel"])
    contact = banque.contacts(expediteur["id"])[0]
    src = banque.comptes(expediteur["id"])[0]
    banque.executer_interac(expediteur, {"source": str(src["id"]), "contact": str(contact["id"]), "montant": "50",
                                         "question": "Ma couleur préférée ?", "reponse": "bleu"})
    assert banque.interac_a_deposer(victime) == []                   # le virement reste invisible
    with pytest.raises(ErreurMetier):
        banque.regler_autodepot(victime, banque.comptes(victime["id"])[0]["id"])
    vid = banque.historique_interac(expediteur)[0][0]["id"]
    with pytest.raises(ErreurMetier):
        banque.deposer_interac(victime, vid, "bleu", banque.comptes(victime["id"])[0]["id"])
    import auth
    import db
    db.ecrire("UPDATE clients SET courriel_verifie = 1 WHERE id = %s", (victime["id"],))      # après vérification
    victime = auth.get_client(victime["id"])
    assert len(banque.interac_a_deposer(victime)) == 1
    banque.deposer_interac(victime, vid, "bleu", banque.comptes(victime["id"])[0]["id"])
    assert solde(banque.comptes(victime["id"])[0]["id"]) == Decimal("50.00")


def test_verification_du_courriel_par_code(appli, ctx):
    c = appli.test_client()
    courriel = f"v{uuid.uuid4().hex[:10]}@exemple.ca"
    r = c.post("/inscription", data={"prenom": "Vera", "nom": "Test", "courriel": courriel, "date_naissance": "1990-01-01",
                                     "mot_de_passe": MDP, "confirmation": MDP, "conditions": "1"}, follow_redirects=True)
    texte = r.get_data(as_text=True)
    code = re.search(r"code de vérification est (\d{6})", texte).group(1)
    assert "Votre courriel n&#39;est pas vérifié" in texte or "pas vérifié" in texte
    mauvais = c.post("/parametres/courriel", data={"code": "000000" if code != "000000" else "111111"}, follow_redirects=True)
    assert "ne correspond pas" in mauvais.get_data(as_text=True)
    bon = c.post("/parametres/courriel", data={"code": code}, follow_redirects=True)
    assert "Courriel vérifié" in bon.get_data(as_text=True)
    import db
    assert db.un("SELECT courriel_verifie AS v FROM clients WHERE courriel = %s", (courriel,))["v"] == 1


# ---------- Connexion : blocage par adresse IP ----------

def test_blocage_par_ip_n_enferme_pas_le_vrai_client(appli, ctx):
    client = nouveau_client()
    pirate = client_depuis(appli, "10.9.9.9")
    for _ in range(6):
        pirate.post("/connexion", data={"identifiant": client["courriel"], "mot_de_passe": "mauvais-mot-de-passe-1"})
    bloque = pirate.post("/connexion", data={"identifiant": client["courriel"], "mot_de_passe": MDP})
    assert bloque.status_code == 401                                  # le pirate reste dehors, même avec le bon mot de passe
    vrai = client_depuis(appli, "10.1.1.1")
    ok = vrai.post("/connexion", data={"identifiant": client["courriel"], "mot_de_passe": MDP})
    assert ok.status_code == 302 and ok.headers["Location"].endswith("/")


def test_blocage_total_apres_beaucoup_d_adresses(appli, ctx, monkeypatch):
    import auth
    monkeypatch.setattr(auth, "ESSAIS_COMPTE_MAX", 4)
    client = nouveau_client()
    for i in range(4):
        client_depuis(appli, f"10.7.7.{i}").post(
            "/connexion", data={"identifiant": client["courriel"], "mot_de_passe": "mauvais-mot-de-passe-1"})
    r = client_depuis(appli, "10.8.8.8").post(
        "/connexion", data={"identifiant": client["courriel"], "mot_de_passe": MDP})
    assert r.status_code == 401


# ---------- Inscription et limites de l'argent de démonstration ----------

def test_inscriptions_limitees_par_adresse(appli, ctx, monkeypatch):
    monkeypatch.setenv("INSCRIPTIONS_PAR_HEURE", "2")
    codes = []
    for i in range(3):
        c = client_depuis(appli, "10.55.5.5")
        r = c.post("/inscription", data={"prenom": "Lim", "nom": "Ite", "courriel": f"l{uuid.uuid4().hex[:8]}@exemple.ca",
                                         "date_naissance": "1990-01-01", "mot_de_passe": MDP, "confirmation": MDP,
                                         "conditions": "1"})
        codes.append(r.status_code)
    assert codes == [302, 302, 400]


def test_mots_de_passe_trop_courants_refuses(ctx):
    import auth
    from db import ErreurMetier
    for mdp in ("motdepasse1", "Password123", "short1", "Azerty12345"):
        with pytest.raises(ErreurMetier):
            auth.valider_mot_de_passe(mdp, "jean@exemple.ca")
    auth.valider_mot_de_passe("Tester2026!", "jean@exemple.ca")


def test_code_d_application_totp_valide_et_non_rejouable(ctx):
    """Le code à 6 chiffres de l'application d'authentification est accepté une seule fois ; un mauvais code est refusé.
    Ce test protège contre un changement d'interface de pyotp lors d'une mise à jour de la bibliothèque."""
    import time

    import pyotp

    import auth
    secret = pyotp.random_base32()
    code = pyotp.TOTP(secret).now()
    pas = auth._pas_totp_valide(secret, code, 0)
    assert pas is not None                                   # code courant accepté
    assert auth._pas_totp_valide(secret, code, pas) is None  # le même code ne passe pas deux fois
    assert auth._pas_totp_valide(secret, " " + code[:3] + " " + code[3:], 0) is not None   # espaces tolérés
    mauvais = f"{(int(code) + 1) % 1000000:06d}"
    assert auth._pas_totp_valide(secret, mauvais, 0) is None
    assert auth._pas_totp_valide(secret, "12345", 0) is None
    precedent = pyotp.TOTP(secret).at(int(time.time()) - 30)  # code de la période précédente : tolérance d'un pas
    assert auth._pas_totp_valide(secret, precedent, 0) is not None


def test_plafond_de_cheques_sur_24_heures(ctx):
    import banque
    from db import ErreurMetier
    client = nouveau_client(bonus="0")
    cheques = banque.comptes(client["id"])[0]
    base = {"compte": str(cheques["id"]), "montant": "2500", "emetteur": "Employeur Inc.",
            "date_cheque": date.today().isoformat()}
    banque.executer_cheque(client, {**base, "numero": "101"})
    banque.executer_cheque(client, {**base, "numero": "102"})
    with pytest.raises(ErreurMetier) as e:
        banque.preparer_cheque(client, {**base, "numero": "103"})
    assert "24 heures" in str(e.value)


# ---------- Divers ----------

def test_export_csv_neutralise_les_formules(appli):
    import app as module
    assert module._cellule_csv("=HYPERLINK(\"http://x\")").startswith("'=")
    assert module._cellule_csv("Virement Interac à Marie") == "Virement Interac à Marie"


def test_demarrage_refuse_sans_secret_key():
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "MINIBANQUE_DEV")}
    r = subprocess.run([sys.executable, "-c", "import app"], cwd=os.path.join(RACINE, "app"), env=env,
                       capture_output=True, text=True)
    assert r.returncode != 0 and "SECRET_KEY est obligatoire" in r.stderr
    env["MINIBANQUE_DEV"] = "1"
    assert subprocess.run([sys.executable, "-c", "import app"], cwd=os.path.join(RACINE, "app"), env=env,
                          capture_output=True, text=True).returncode == 0


def test_fermeture_conserve_l_historique(ctx):
    import banque
    import db
    client = nouveau_client(bonus="0")
    epargne_id = banque.ouvrir_compte(client, {"type": "EPARGNE"})
    banque.fermer_compte(client, epargne_id)
    ligne = db.un("SELECT statut FROM comptes_bancaires WHERE id = %s", (epargne_id,))
    assert ligne["statut"] == "FERME"
