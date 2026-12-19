"""Test de bout en bout de MiniBanque 2.0 (Playwright + Chrome).

Prérequis : application lancée avec DEMO_COURRIEL=demo@minibanque.ca, DEMO_MOT_DE_PASSE=Banque2026 et
AFFICHER_CODE_COURRIEL=1 (le code de vérification du courriel est alors affiché à l'écran),
pip install playwright pyotp && playwright install chromium.
Lancer : python tests/test_parcours.py   (MINIBANQUE_URL pour une autre adresse ; localhost pour Face ID)
"""
import os, re, sys, time, datetime, pyotp
from playwright.sync_api import sync_playwright
B = os.environ.get("MINIBANQUE_URL", "http://localhost:8000"); CAP = os.environ.get("CAPTURES", __import__("tempfile").gettempdir() + os.sep) ; T = os.path.dirname(os.path.abspath(__file__)) + "/"
def ok(c, m):
    print(("OK   " if c else "ÉCHEC ") + m)
    if not c: raise SystemExit(1)
def choisir(p, sel, texte):
    for o in p.locator(f"{sel} option").all():
        if texte in o.inner_text():
            p.select_option(sel, o.get_attribute("value")); return
    raise AssertionError(f"option {texte} absente de {sel}")
def msg(p): return p.inner_text("main").replace("\u202f", " ").replace("\xa0", " ")
def confirmer(p):
    p.click("button[value=confirmer]"); p.wait_for_load_state()
    if "/recu" not in p.url: print("APRES CONFIRMER:", p.url, msg(p)[:400])
    p.wait_for_url("**/recu", timeout=5000)
U = f"guy{int(time.time())}@exemple.ca"
# Le client démo ne doit pas avoir le dépôt automatique au départ (sinon pas de question de sécurité).
import subprocess
# MINIBANQUE_SQL = commande qui lit le SQL sur son entrée standard (ex. « mysql -uminibanque -p... minibanque »).
if os.environ.get("MINIBANQUE_SQL"):
    subprocess.run(os.environ["MINIBANQUE_SQL"].split(), input="UPDATE clients SET autodepot_compte_id = NULL WHERE courriel = 'demo@minibanque.ca'",
                   text=True, check=False, capture_output=True)

with sync_playwright() as pw:
    nav = pw.chromium.launch(args=["--no-sandbox"])
    ctx = nav.new_context(viewport={"width": 1280, "height": 900}, locale="fr-CA"); p = ctx.new_page()
    cdp = ctx.new_cdp_session(p); cdp.send("WebAuthn.enable")
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})

    # --- Inscription
    p.goto(B + "/"); ok(p.url.endswith("/connexion"), "non connecté -> page de connexion")
    p.screenshot(path=CAP + "01_connexion.png", full_page=True)
    p.click("text=Devenir client"); p.screenshot(path=CAP + "02_inscription.png", full_page=True)
    p.fill("#prenom", "Guy"); p.fill("#nom", "Kuedjeu"); p.fill("#courriel", U); p.fill("#telephone", "418 555-0199")
    p.fill("#date_naissance", "2010-01-01"); p.fill("#mot_de_passe", "Secret2026"); p.fill("#confirmation", "Secret2026"); p.check("input[name=conditions]")
    p.click("form button[type=submit]")
    ok("18 ans" in msg(p), "inscription refusée si moins de 18 ans")
    p.fill("#date_naissance", "1996-03-15"); p.fill("#mot_de_passe", "Secret2026"); p.fill("#confirmation", "Secret2026"); p.click("form button[type=submit]")
    p.wait_for_url(B + "/")
    ok("Bienvenue chez MiniBanque" in msg(p) and "1 000,00" in msg(p), "inscription -> compte chèques avec 1 000 $ de bienvenue")
    code = re.search(r"code de vérification est (\d{6})", msg(p)); ok(code, "code de vérification du courriel affiché (courriel simulé)")
    p.goto(B + "/parametres/courriel"); p.fill("#code", code.group(1)); p.click("form button.btn-primaire")
    ok("Courriel vérifié" in msg(p), "courriel vérifié par code")
    p.screenshot(path=CAP + "03_accueil_nouveau.png", full_page=True)

    # --- Ouvrir épargne et carte
    p.goto(B + "/ouvrir"); p.check("input[name=type][value=EPARGNE]"); p.fill("#surnom", "Voyage")
    choisir(p, "#source", "Chèques"); p.fill("#depot", "200"); p.screenshot(path=CAP + "04_ouvrir.png", full_page=True)
    p.click("form button.btn-plein"); p.wait_for_url("**/recu")
    ok("Produit ouvert" in msg(p) and "200,00" in msg(p), "compte d'épargne ouvert avec dépôt de 200 $")
    p.goto(B + "/ouvrir"); p.check("input[name=type][value=CREDIT]"); p.click("form button.btn-plein")
    ok("limite de crédit" in msg(p).lower(), "carte refusée sans limite choisie")
    p.check("input[name=type][value=CREDIT]"); p.check("input[name=limite][value='1000']"); p.click("form button.btn-plein"); p.wait_for_url("**/recu")
    ok("1 000,00" in msg(p), "carte de crédit ouverte (limite 1 000 $)")

    # --- Virement entre comptes (3 étapes)
    p.goto(B + "/virements"); choisir(p, "#source", "Chèques"); choisir(p, "#destination", "Voyage"); p.fill("#montant", "5000")
    p.click("form button.btn-plein"); ok("Fonds insuffisants" in msg(p), "virement refusé : fonds insuffisants")
    choisir(p, "#destination", "Chèques"); p.fill("#montant", "50"); p.click("form button.btn-plein")
    ok("deux comptes différents" in msg(p), "virement refusé : même compte")
    choisir(p, "#destination", "Voyage"); p.fill("#montant", "50,25"); p.click("form button.btn-plein")
    ok("Vérifiez avant de confirmer" in p.content() and "50,25" in msg(p), "étape de vérification")
    p.screenshot(path=CAP + "05_verification.png", full_page=True)
    confirmer(p); ok("Virement effectué" in msg(p), "virement confirmé avec reçu")
    p.screenshot(path=CAP + "06_recu.png", full_page=True)

    # --- Carte : achat démo, verrouillage, paiement
    p.goto(B + "/"); p.click(".compte-ligne a:has-text('Carte de crédit')")
    carte_url = p.url
    p.select_option("#marchand", "Metro Plus"); p.fill("#outils #montant", "120"); p.click("#outils button[type=submit]")
    ok("Achat de 120,00" in msg(p), "achat de démonstration sur la carte")
    p.click("button:has-text('Verrouiller la carte')"); ok("Carte verrouillée" in msg(p), "carte verrouillée")
    p.fill("#outils #montant", "10"); p.click("#outils button[type=submit]"); ok("verrouillée" in msg(p), "achat refusé carte verrouillée")
    p.click("button:has-text('Déverrouiller la carte')")
    p.screenshot(path=CAP + "07_carte.png", full_page=True)
    p.click("text=Payer la carte"); choisir(p, "#source", "Chèques"); p.fill("#montant", "500"); p.click("form button.btn-plein")
    ok("dépasse le solde dû" in msg(p), "paiement de carte > solde dû refusé")
    p.fill("#montant", "20"); p.click("form button.btn-plein"); confirmer(p); ok("Virement effectué" in msg(p), "paiement de la carte")

    # --- Interac vers le client démo
    p.goto(B + "/interac"); ok("Ajoutez d'abord un destinataire" in msg(p), "Interac sans destinataire -> invitation à en ajouter")
    p.click("text=Ajouter un destinataire"); p.fill("#nom", "Alex Démo"); p.fill("#courriel", U); p.click("button[value=liste]")
    ok("vous-même" in msg(p), "impossible de s'ajouter soi-même")
    p.fill("#nom", "Alex Démo"); p.fill("#courriel", "demo@minibanque.ca"); p.click("button[value=envoyer]")
    p.wait_for_url("**/interac?contact=*")
    choisir(p, "#source", "Chèques"); p.fill("#montant", "3500"); p.click("form button.btn-plein")
    ok("3 000,00" in msg(p), "Interac > 3 000 $ refusé")
    p.fill("#montant", "75"); p.fill("#message", "Pour le souper"); p.fill("#question", "Ville de notre rencontre ?"); p.fill("#reponse", "souper")
    p.click("form button.btn-plein"); ok("ne doit pas apparaître" in msg(p), "réponse présente dans le message refusée")
    p.fill("#reponse", "Chicoutimi"); p.click("form button.btn-plein"); ok("Question de sécurité" in msg(p), "vérification Interac")
    confirmer(p); ok("Virement Interac envoyé" in msg(p), "Interac envoyé")
    p.screenshot(path=CAP + "08_interac_recu.png", full_page=True)

    # --- Le client démo dépose le virement
    ctx2 = nav.new_context(viewport={"width": 1280, "height": 900}); a = ctx2.new_page()
    a.goto(B + "/connexion"); a.fill("#identifiant", "demo@minibanque.ca"); a.fill("#mot_de_passe", "Banque2026"); a.click("form button[type=submit]")
    a.wait_for_url(B + "/"); ok("vous a envoyé 75,00" in msg(a), "le destinataire voit le virement à déposer")
    a.screenshot(path=CAP + "09_accueil_demo.png", full_page=True)
    a.click(".avis"); a.fill("#reponse", "Montreal"); a.click("form.formulaire button[type=submit]")
    ok("Il vous reste 2 essais" in msg(a), "mauvaise réponse -> essais restants")
    a.fill("#reponse", "chicoutimi"); a.click("form.formulaire button[type=submit]"); a.wait_for_url("**/recu")
    ok("Virement Interac déposé" in msg(a), "dépôt du virement avec la bonne réponse (sans tenir compte des majuscules)")
    # autodépôt
    a.goto(B + "/parametres"); choisir(a, "#compte-auto", "Chèques"); a.click("#interac button[type=submit]")
    ok("Dépôt automatique activé" in msg(a), "le client démo active le dépôt automatique")

    p.goto(B + "/interac"); choisir(p, "#contact", "Alex"); choisir(p, "#source", "Chèques"); p.fill("#montant", "10"); p.click("form button.btn-plein")
    ok("dépôt automatique" in msg(p), "vérification : destinataire au dépôt automatique, pas de question")
    confirmer(p); ok("déjà dans son compte" in msg(p), "Interac déposé automatiquement")

    # Interac vers un non-client puis annulation
    p.goto(B + "/interac/destinataires"); p.fill("#nom", "Marie Ami"); p.fill("#courriel", "marie@exemple.com"); p.click("button[value=envoyer]")
    choisir(p, "#source", "Chèques"); p.fill("#montant", "40"); p.fill("#question", "Nom de mon chat ?"); p.fill("#reponse", "Minou")
    p.click("form button.btn-plein"); confirmer(p)
    p.goto(B + "/interac/historique"); p.screenshot(path=CAP + "10_historique_interac.png", full_page=True)
    p.click(".compte-ligne a:has-text('Marie Ami')"); p.click("a.btn:has-text('Annuler le virement')"); p.click(".dialogue button[type=submit]")
    ok("retournés dans votre compte" in msg(p) and "Annulé" in msg(p), "Interac en attente annulé et remboursé")

    # --- Factures
    p.goto(B + "/factures"); p.click("text=Ajouter un fournisseur")
    p.select_option("#fournisseur", "HYDRO"); p.fill("#reference", "12"); p.click("button[value=liste]"); ok("6 à 20" in msg(p), "numéro de fournisseur invalide refusé")
    p.select_option("#fournisseur", "HYDRO"); p.fill("#reference", "2990 0441 7781"); p.fill("#surnom", "Appart"); p.click("button[value=payer]")
    p.wait_for_url("**/factures"); choisir(p, "#beneficiaire", "Hydro"); choisir(p, "#source", "Chèques"); p.fill("#montant", "45,60")
    p.click("form button.btn-plein"); confirmer(p); ok("Paiement effectué" in msg(p), "facture payée aujourd'hui")
    p.goto(B + "/factures"); choisir(p, "#beneficiaire", "Hydro"); choisir(p, "#source", "Voyage"); p.fill("#montant", "60")
    p.fill("#date", (datetime.date.today() + datetime.timedelta(days=20)).isoformat()); p.click("form button.btn-plein"); confirmer(p)
    ok("Paiement prévu" in msg(p), "paiement de facture prévu dans 20 jours")
    p.goto(B + "/factures/historique"); p.screenshot(path=CAP + "11_factures.png", full_page=True)
    p.once("dialog", lambda d: d.accept()); p.click("button:has-text('Annuler')")
    ok("Paiement prévu annulé" in msg(p), "paiement prévu annulé")

    # --- Chèque
    p.goto(B + "/cheques"); choisir(p, "#compte", "Chèques"); p.fill("#montant", "150"); p.fill("#emetteur", "Garda World"); p.fill("#numero", "1042")
    p.fill("#date_cheque", (datetime.date.today() + datetime.timedelta(days=3)).isoformat())
    p.set_input_files("#recto", T + "recto.png"); p.set_input_files("#verso", T + "faux.png"); p.click("form button.btn-plein")
    ok("postdaté" in msg(p), "chèque postdaté refusé")
    p.fill("#date_cheque", datetime.date.today().isoformat()); p.set_input_files("#recto", T + "recto.png"); p.set_input_files("#verso", T + "faux.png")
    p.click("form button.btn-plein"); ok("doit être une image" in msg(p), "photo qui n'est pas une image refusée")
    p.set_input_files("#recto", T + "recto.png"); p.set_input_files("#verso", T + "verso.png"); p.click("form button.btn-plein")
    confirmer(p); ok("Chèque déposé" in msg(p), "chèque déposé")
    p.goto(B + "/cheques"); choisir(p, "#compte", "Chèques"); p.fill("#montant", "150"); p.fill("#emetteur", "garda world"); p.fill("#numero", "1042")
    p.fill("#date_cheque", datetime.date.today().isoformat()); p.set_input_files("#recto", T + "recto.png"); p.set_input_files("#verso", T + "verso.png")
    p.click("form button.btn-plein"); ok("déjà été déposé" in msg(p), "même chèque déposé deux fois refusé")
    p.screenshot(path=CAP + "12_cheque.png", full_page=True)

    # --- Recherche
    p.fill(".recherche-entete input", "Hydro"); p.press(".recherche-entete input", "Enter")
    ok("1 résultat" in msg(p) and "Hydro-Québec" in msg(p), "recherche « Hydro »")
    r = p.request.get(B + "/recherche?q=Interac&format=csv"); ok(r.headers["content-type"].startswith("text/csv") and "Virement Interac" in r.text(), "export CSV")
    p.screenshot(path=CAP + "13_recherche.png", full_page=True)

    # --- Fermer le compte d'épargne
    p.goto(B + "/"); p.click(".compte-ligne a:has-text('Voyage')"); epargne = p.url
    p.click("a:has-text('Fermer')"); ok("Virer le solde" in msg(p), "fermeture avec solde -> proposer de virer le solde")
    p.click(".dialogue a:has-text('Virer le solde')"); choisir(p, "#destination", "Chèques"); p.click("form button.btn-plein"); confirmer(p)
    p.goto(epargne + "?fermer=1"); p.click(".dialogue button[type=submit]"); ok("est fermé" in msg(p), "compte d'épargne fermé (solde 0)")

    # --- Face ID puis connexion sans mot de passe
    p.goto(B + "/parametres"); p.fill("#nom-appareil", "iPhone de Guy"); p.click("form.ajout-cle button[type=submit]")
    p.wait_for_selector("text=est prêt"); ok("iPhone de Guy" in msg(p), "Face ID ajouté")
    p.screenshot(path=CAP + "14_parametres.png", full_page=True)
    p.click(".deconnexion button"); ok(p.url.endswith("/connexion") and "déconnecté" in msg(p), "déconnexion")
    p.click("[data-action=cle-connexion]"); p.wait_for_url(B + "/"); ok("Bonjour, Guy" in p.inner_text("body"), "connexion par Face ID sans mot de passe")

    # --- Validation en deux étapes optionnelle
    p.goto(B + "/parametres"); p.click("a:has-text('Activer')"); p.click(".cle-manuelle summary")
    secret = p.inner_text(".secret code").replace(" ", ""); p.fill("#code", pyotp.TOTP(secret).now()); p.click("form.formulaire button[type=submit]")
    ok("deux étapes activée" in msg(p), "validation en deux étapes activée")
    p.click(".deconnexion button"); p.fill("#identifiant", U); p.fill("#mot_de_passe", "Secret2026"); p.click("form button[type=submit]")
    ok(p.url.endswith("/connexion/verification"), "avec 2 étapes : code demandé après le mot de passe")
    t = pyotp.TOTP(secret); c = t.now()
    while c == t.at(time.time() - 30) or True:
        time.sleep(31 - time.time() % 30); c = t.now(); break
    p.fill("#code", c); p.click("form button[type=submit]"); p.wait_for_url(B + "/"); ok("Bonjour, Guy" in p.inner_text("body"), "connexion mot de passe + code")
    p.goto(B + "/parametres"); p.fill("#mdp_desactiver", "Secret2026"); p.click("button:has-text('Désactiver')")
    ok("seul le mot de passe" in msg(p), "validation en deux étapes désactivée")
    p.click(".deconnexion button"); p.fill("#identifiant", U); p.fill("#mot_de_passe", "Secret2026"); p.click("form button[type=submit]")
    p.wait_for_url(B + "/"); ok(True, "connexion par mot de passe seul (1 facteur)")
    p.screenshot(path=CAP + "15_accueil_bureau.png", full_page=True)

    # --- Version téléphone
    m = nav.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True); mp = m.new_page()
    mp.goto(B + "/connexion"); mp.screenshot(path=CAP + "16_tel_connexion.png", full_page=True)
    mp.fill("#identifiant", "demo@minibanque.ca"); mp.fill("#mot_de_passe", "Banque2026"); mp.click("form button[type=submit]"); mp.wait_for_url(B + "/")
    mp.screenshot(path=CAP + "17_tel_accueil.png", full_page=True)
    mp.goto(B + "/interac"); mp.screenshot(path=CAP + "18_tel_interac.png", full_page=True)
    mp.goto(B + "/plus"); mp.screenshot(path=CAP + "19_tel_plus.png", full_page=True)
    nav.close()
print("Tous les tests passent.")
