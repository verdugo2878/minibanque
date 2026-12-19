/* MiniBanque : comportements des pages de connexion et de sécurité.
   - afficher / masquer le mot de passe ;
   - état « en cours » sur les boutons d'envoi ;
   - Face ID, Touch ID, empreinte, Windows Hello par clé d'accès (WebAuthn).
   Sans JavaScript, la connexion par mot de passe + code d'application fonctionne quand même. */
(function () {
  "use strict";

  var jeton = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  // ---------- Afficher / masquer le mot de passe ----------
  document.querySelectorAll(".voir-mdp").forEach(function (bouton) {
    var champ = document.getElementById(bouton.getAttribute("aria-controls"));
    var texte = bouton.querySelector("span");
    bouton.addEventListener("click", function () {
      var visible = champ.type === "password";
      champ.type = visible ? "text" : "password";
      bouton.setAttribute("aria-pressed", String(visible));
      texte.textContent = visible ? "Masquer" : "Afficher";
      champ.focus();
    });
  });

  // ---------- Codes à 6 chiffres : chiffres seulement (le collage reste permis) ----------
  document.querySelectorAll(".champ-code").forEach(function (champ) {
    champ.addEventListener("input", function () {
      var propre = champ.value.replace(/\D/g, "").slice(0, 6);
      if (propre !== champ.value) champ.value = propre;
    });
  });

  // ---------- Confirmation avant une action irréversible ----------
  document.querySelectorAll("form[data-confirmer]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (!window.confirm(form.getAttribute("data-confirmer"))) e.preventDefault();
    });
  });

  // ---------- Bouton « en cours » pendant l'envoi ----------
  function occuper(bouton, libelle) {
    if (!bouton) return function () {};
    bouton.dataset.avant = bouton.innerHTML;
    bouton.disabled = true;
    bouton.setAttribute("aria-busy", "true");
    bouton.innerHTML = '<span class="roue" aria-hidden="true"></span><span>' + libelle + "</span>";
    return function () { liberer(bouton); };
  }
  function liberer(bouton) {
    if (!bouton.hasAttribute("aria-busy")) return;
    bouton.disabled = false;
    bouton.removeAttribute("aria-busy");
    bouton.innerHTML = bouton.dataset.avant;
  }
  document.querySelectorAll("form[data-envoi]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (!form.noValidate && !form.checkValidity()) return;
      var bouton = e.submitter || form.querySelector('[type="submit"]');
      // Un bouton désactivé n'envoie pas son name=value (ex. etape=confirmer) : on le recopie.
      if (bouton && bouton.name) {
        var cache = document.createElement("input");
        cache.type = "hidden"; cache.name = bouton.name; cache.value = bouton.value;
        form.appendChild(cache);
      }
      occuper(bouton, form.getAttribute("data-envoi"));
    });
  });
  // Retour arrière du navigateur : les boutons redeviennent utilisables.
  window.addEventListener("pageshow", function () {
    document.querySelectorAll("[aria-busy]").forEach(liberer);
  });

  // ---------- Messages d'erreur Face ID ----------
  var zoneErreur = document.getElementById("erreur-cle");
  function montrerErreur(texte) {
    if (!zoneErreur) return window.alert(texte);
    zoneErreur.querySelector("span").textContent = texte;
    zoneErreur.hidden = false;
    zoneErreur.scrollIntoView({ block: "nearest" });
  }
  function cacherErreur() { if (zoneErreur) zoneErreur.hidden = true; }

  // ---------- WebAuthn : conversions base64url <-> octets ----------
  function versOctets(b64) {
    var s = b64.replace(/-/g, "+").replace(/_/g, "/");
    while (s.length % 4) s += "=";
    var bin = atob(s), out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out.buffer;
  }
  function versB64(buf) {
    var octets = new Uint8Array(buf), bin = "";
    for (var i = 0; i < octets.length; i++) bin += String.fromCharCode(octets[i]);
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function optionsCreation(o) {
    o.challenge = versOctets(o.challenge);
    o.user.id = versOctets(o.user.id);
    (o.excludeCredentials || []).forEach(function (c) { c.id = versOctets(c.id); });
    return o;
  }
  function optionsConnexion(o) {
    o.challenge = versOctets(o.challenge);
    (o.allowCredentials || []).forEach(function (c) { c.id = versOctets(c.id); });
    return o;
  }
  function serialiser(cred) {
    var r = cred.response, rep = { clientDataJSON: versB64(r.clientDataJSON) };
    if (r.attestationObject) {
      rep.attestationObject = versB64(r.attestationObject);
      if (r.getTransports) rep.transports = r.getTransports();
    } else {
      rep.authenticatorData = versB64(r.authenticatorData);
      rep.signature = versB64(r.signature);
      if (r.userHandle) rep.userHandle = versB64(r.userHandle);
    }
    return {
      id: cred.id, rawId: versB64(cred.rawId), type: cred.type, response: rep,
      authenticatorAttachment: cred.authenticatorAttachment || null,
      clientExtensionResults: cred.getClientExtensionResults ? cred.getClientExtensionResults() : {}
    };
  }

  function poster(url, corps) {
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": jeton },
      body: JSON.stringify(corps || {})
    }).then(function (rep) {
      return rep.json().catch(function () { return {}; }).then(function (json) {
        if (!rep.ok) throw new Error(json.erreur || "Le serveur a refusé la demande (" + rep.status + ").");
        return json;
      });
    });
  }

  function messageNavigateur(err) {
    if (err && err.name === "NotAllowedError") return "Vérification annulée ou délai dépassé. Réessayez.";
    if (err && err.name === "InvalidStateError") return "Cet appareil est déjà enregistré pour votre compte.";
    if (err && err.name === "SecurityError") return "Adresse non autorisée pour Face ID : utilisez HTTPS ou localhost, sans adresse IP.";
    return (err && err.message) || "La vérification a échoué. Réessayez.";
  }

  // Face ID n'est utilisable qu'en contexte sécurisé (HTTPS ou localhost).
  var possible = window.isSecureContext && !!window.PublicKeyCredential && !!navigator.credentials;
  if (!possible) {
    document.querySelectorAll("[data-cle-connexion], [data-cle-ajout]").forEach(function (zone) {
      zone.querySelectorAll('[data-action="cle-connexion"], .ajout-cle .actions, .ajout-cle .champ').forEach(function (el) { el.hidden = true; });
      zone.querySelectorAll(".indisponible").forEach(function (el) { el.hidden = false; });
    });
  }

  // ---------- Connexion avec Face ID ----------
  var zoneConnexion = document.querySelector("[data-cle-connexion]");
  if (zoneConnexion && possible) {
    var boutonCle = zoneConnexion.querySelector('[data-action="cle-connexion"]');
    boutonCle.addEventListener("click", function () {
      cacherErreur();
      var liberer = occuper(boutonCle, "En attente de Face ID…");
      poster(zoneConnexion.getAttribute("data-options"))
        .then(function (o) { return navigator.credentials.get({ publicKey: optionsConnexion(o) }); })
        .then(function (cred) { return poster(zoneConnexion.getAttribute("data-verifier"), serialiser(cred)); })
        .then(function (rep) { window.location.assign(rep.suite); })
        .catch(function (err) { liberer(); montrerErreur(messageNavigateur(err)); boutonCle.focus(); });
    });
  }

  // ---------- Ajout d'un appareil (page Sécurité) ----------
  var zoneAjout = document.querySelector("[data-cle-ajout]");
  if (zoneAjout && possible) {
    var form = zoneAjout.querySelector('[data-action="cle-ajout"]');
    var nom = form.querySelector('[name="nom"]');
    var ua = navigator.userAgent;
    nom.placeholder = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Téléphone Android"
      : /Macintosh/.test(ua) ? "Mac" : /Windows/.test(ua) ? "PC Windows" : "Cet appareil";
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      cacherErreur();
      var liberer = occuper(form.querySelector('[type="submit"]'), "Suivez les instructions de l'appareil…");
      poster(zoneAjout.getAttribute("data-options"))
        .then(function (o) { return navigator.credentials.create({ publicKey: optionsCreation(o) }); })
        .then(function (cred) {
          var corps = serialiser(cred);
          corps.nom = nom.value.trim() || nom.placeholder;
          return poster(zoneAjout.getAttribute("data-enregistrer"), corps);
        })
        .then(function (rep) { window.location.assign(rep.suite); })
        .catch(function (err) { liberer(); montrerErreur(messageNavigateur(err)); });
    });
  }
})();
