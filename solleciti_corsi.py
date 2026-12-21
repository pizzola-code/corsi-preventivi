# -*- coding: utf-8 -*-
"""Solleciti ai corsi senza partecipanti nominati (Andrea, 5 ott 2026).

Per ogni ordine di corso (riga d'ordine = ordine + corso) con evento in programma e NESSUNA persona nominata:
  - 3 giorni prima dell'inizio: promemoria alla scuola dal portale HubSpot (stessi destinatari dell'invito),
    solo se l'invito e' partito da almeno 24 ore;
  - 1 giorno prima: secondo promemoria alla scuola (se l'invito e' partito da almeno 6 ore) e avviso interno
    al team con l'elenco dei corsi ancora senza partecipanti;
  - 6 ore prima: ultimo avviso interno (la nomina si chiude 4 ore prima).
Ogni passo parte una volta sola (registro `ordini_corsi_gestiti.txt`, chiavi `ordine|codice|sollecito3`, `|sollecito1`,
`|allarme1`, `|allarme6`). Con CORSI_INVIO_AUTOMATICO diverso da 1 non parte nessuna e-mail alla scuola: solo l'avviso interno.
"""
import datetime
import io
import os
import sys

import corsi_ordini as O

C = O.C
EV, REG = "2-143900361", "2-143900355"
EMAIL_PROMEMORIA = 485046044875          # «CORSI - Promemoria nomina partecipanti (invio da API)»
ORE_3G, ORE_1G, ORE_ALLARME = 72, 24, 6


def _ore_a(iso):
    ini = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (ini - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 3600.0


def _ore_da(iso):
    d = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (datetime.datetime.now(datetime.timezone.utc) - d).total_seconds() / 3600.0


_MEMO = {}


def _leggi(percorso):
    """GET con memo per giro (29/10/2026): gli stessi 7-10 eventi e le stesse trattative erano riletti decine di volte a giro."""
    if percorso not in _MEMO:
        _MEMO[percorso] = C.hs(percorso)
    return _MEMO[percorso]


def nominati(evento_id, ordine):
    k = ("nominati", str(evento_id), ordine)
    if k in _MEMO:
        return _MEMO[k]
    r = C.hs("/crm/v3/objects/%s/search" % REG, {"filterGroups": [{"filters": [
        {"propertyName": "event_id", "operator": "EQ", "value": str(evento_id)},
        {"propertyName": "ordine_corso", "operator": "EQ", "value": ordine},
        {"propertyName": "status", "operator": "NEQ", "value": "Canceled"}]}], "properties": ["email"], "limit": 1}, "POST")
    _MEMO[k] = r.get("total", len(r.get("results", [])))
    return _MEMO[k]


def allerta_agente(deal_id, azienda_id, scuola, corsi, chiave):
    """Compito in HubSpot + SMS all'agente dell'ordine (proprietario dell'affare ERP): la scuola non ha ancora indicato i
    partecipanti. Una volta per chiave (registro). In prova (ALLERTA_PROVA_OWNER=<id proprietario>) tutto va a quella persona."""
    gia = O.registro()
    if chiave in gia:
        return False
    owner = os.environ.get("ALLERTA_PROVA_OWNER") or C.hs("/crm/v3/objects/deals/%s?properties=hubspot_owner_id" % deal_id)["properties"].get("hubspot_owner_id")
    if not owner:
        print("  [allerta agente] %s: l'ordine non ha un agente" % scuola)
        return False
    O.segna(chiave)          # PRIMA di creare compito e SMS: al massimo una volta, anche se un passo seguente va in errore
    # seconda difesa: se il registro non si e' salvato, HubSpot dice comunque se l'agente ha gia' il compito (ultime 20 ore)
    try:
        esistenti = C.hs("/crm/v4/objects/deals/%s/associations/tasks" % deal_id).get("results", [])
        if esistenti:
            r = C.hs("/crm/v3/objects/tasks/batch/read", {"properties": ["hs_task_subject", "hs_createdate"],
                     "inputs": [{"id": str(x["toObjectId"])} for x in esistenti[:50]]}, "POST").get("results", [])
            limite = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=20)).isoformat()
            for x in r:
                p = x["properties"]
                if (p.get("hs_task_subject") or "").startswith("Corsi:") and "non ha ancora indicato" in (p.get("hs_task_subject") or "")                         and (p.get("hs_createdate") or "") >= limite[:19]:
                    print("  [allerta agente] %s: compito gia' presente, non ne creo un altro" % scuola)
                    return False
    except Exception as e:
        print("  [allerta agente] controllo compiti esistenti non riuscito (%s)" % type(e).__name__)
    domani = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).strftime("%Y-%m-%dT06:00:00Z")
    elenco = "\n".join("- %s (%s)" % (c["corso"], c["quando"]) for c in corsi)
    corpo = ("La scuola non ha ancora indicato chi partecipa ai corsi ordinati:\n%s\n\n"
             "L'invito con il link per indicare i partecipanti e' gia' partito alla scuola. Puoi ricordarglielo con una telefonata: "
             "basta il link nell'e-mail ricevuta (anche nella posta indesiderata). Se la scuola ti manda i nomi, inoltrali all'assistenza corsi "
             "con scuola, corso, nome, cognome ed e-mail." % elenco)
    t = C.hs("/crm/v3/objects/tasks", {"properties": {
        "hs_task_subject": "Corsi: %s non ha ancora indicato i partecipanti" % scuola,
        "hs_task_body": corpo.replace("\n", "<br>"), "hs_task_type": "CALL", "hs_task_priority": "HIGH",
        "hs_task_status": "NOT_STARTED", "hubspot_owner_id": owner, "hs_timestamp": domani}}, "POST")
    if t.get("id"):
        for tipo, idx in (("deals", deal_id), ("companies", azienda_id)):
            if not idx:
                continue
            try:
                C.lega("tasks", t["id"], tipo, idx)
            except Exception as e:
                print("  [allerta agente] collegamento %s non riuscito (%s)" % (tipo, type(e).__name__))
    # SMS: il cellulare dell'agente e' nella sua scheda contatto (stesso indirizzo e-mail del proprietario)
    esito = "senza cellulare"
    try:
        mail = C.hs("/crm/v3/owners/%s?idProperty=id" % owner).get("email")
        r = C.hs("/crm/v3/objects/contacts/search", {"filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": mail}]}],
                 "properties": ["mobilephone", "phone"], "limit": 1}, "POST").get("results", [])
        num = None
        for k in ("mobilephone", "phone"):
            num = num or C.numero_cellulare((r[0]["properties"].get(k) if r else None) or "")
        if num:
            testo = ("Spaggiari: la scuola %s non ha ancora indicato i partecipanti ai corsi ordinati. "
                     "Puoi ricordarglielo? Dettagli nel compito su HubSpot." % scuola[:40])
            esito = C.invia_sms(num, testo[:300])
    except Exception as e:
        esito = "errore SMS (%s)" % type(e).__name__
    print("  [allerta agente] %s -> compito %s, SMS: %s" % (scuola, t.get("id"), esito))
    return True


GIORNI_SOLLECITO_ORDINE = 3      # primo sollecito: 3 giorni dopo l'ordine, per i corsi ancora senza partecipanti e lontani piu' di 72 ore


def sollecito_anticipato(ordini, gia, auto, prova):
    """Una sola e-mail per ORDINE (non per corso), con i corsi che non hanno ancora nessun partecipante indicato e che
    iniziano fra piu' di 72 ore (quelli piu' vicini li seguono i solleciti a 3 e 1 giorno). Una volta sola per ordine."""
    per_ordine = {}
    for o in ordini:                                   # solo righe gia' invitate e ordini non ancora sollecitati
        if "%s|%s|inviato" % (o["num"], o["sku"]) not in gia or "%s|sollecito_ordine" % o["num"] in gia:
            continue
        per_ordine.setdefault(o["num"], []).append(o)
    for num, righe in per_ordine.items():
        deal = righe[0]["deal"]
        creato = _leggi("/crm/v3/objects/deals/%s?properties=createdate" % deal)["properties"].get("createdate")
        if not creato or _ore_da(creato) < GIORNI_SOLLECITO_ORDINE * 24:
            continue
        voci = []
        for o in righe:
            base = O.CORSO.match(o["sku"]).group(1)
            ev, _ = O.evento_per(base, crea=False, prova=True)
            if not ev:
                continue
            p = ev["properties"] if "start_datetime" in ev["properties"] else _leggi(
                "/crm/v3/objects/%s/%s?properties=name,start_datetime,end_datetime,annullato" % (EV, ev["id"]))["properties"]
            if not p.get("start_datetime") or p.get("annullato") == "true" or _ore_a(p["start_datetime"]) <= ORE_3G:
                continue
            if nominati(ev["id"], o["num"]) > 0:
                continue
            v, _ = O.prepara(o, True)
            if v and not v.get("mancante"):
                voci.append(v)
        if not voci:
            continue
        voci = voci[:8]
        dest, motivo = O.destinatari(voci[0]["azienda_id"], voci[0].get("ordine"))
        if not dest:
            print("  [solleciti] %s: destinatari da decidere (%s)" % (num, motivo))
            continue
        agente = O.email_agente(deal)
        cc = O.CC_FISSI + ([agente] if agente and agente not in O.CC_FISSI else [])
        dati = O.dati_email(voci)
        dati["oggetto"] = ("Promemoria: indicate chi partecipa al corso «%s»" % voci[0]["corso"]) if len(voci) == 1 else "Promemoria: indicate chi partecipa ai vostri corsi"
        print("  [solleciti] ordine %s: %d corsi senza partecipanti -> %s%s" % (num, len(voci), ", ".join(e for e, _ in dest), " [prova]" if prova or not auto else ""))
        if prova or not auto:
            continue
        O.invia([e for e, _ in dest], cc, dati)
        O.segna("%s|sollecito_ordine" % num)
        allerta_agente(deal, voci[0]["azienda_id"], O.pulito(voci[0]["azienda"].get("name")), voci, "%s|allerta_agente" % num)


def sollecito_registrazioni(ordini, gia, auto, prova):
    """Ordini di REGISTRAZIONE (corso gia' svolto, 1 o 3 posti) con la e-mail di nomina partita ma nessuna persona indicata:
    dopo 3 giorni un promemoria alla scuola (stesso modello della nomina alla registrazione), dopo 7 giorni un avviso al team.
    Una volta sola per passo (registro `ordine|codice|sollecito_reg` e `|allarme_reg`). 16/10/2026."""
    for o in ordini:
        m = O.CORSO.match(o["sku"])
        if not m or m.group(2) == "I" or "%s|%s|inviato" % (o["num"], o["sku"]) not in gia:
            continue
        ev, _ = O.evento_per(m.group(1), crea=False, prova=True)
        if not ev:
            continue
        p = _leggi("/crm/v3/objects/%s/%s?properties=name,start_datetime,end_datetime,recording_link,annullato" % (EV, ev["id"]))["properties"]
        if p.get("annullato") == "true" or not p.get("recording_link") or _ore_a(p.get("end_datetime") or p["start_datetime"]) > 0:
            continue                                   # solo corsi svolti con la registrazione su Vimeo
        k1, k2 = "%s|%s|sollecito_reg" % (o["num"], o["sku"]), "%s|%s|allarme_reg" % (o["num"], o["sku"])
        if k1 in gia and k2 in gia:
            continue
        if nominati(ev["id"], o["num"]) > 0:
            continue
        creato = _leggi("/crm/v3/objects/deals/%s?properties=createdate" % o["deal"])["properties"].get("createdate")
        fine = p.get("end_datetime") or p["start_datetime"]
        if not creato:
            continue
        # 24/11/2026 (ordine 2026EN19268: ordinato il 9/11 per la diretta del 16/11, nessuno nominato; dopo la nomina tardiva con il link
        # alla registrazione non partiva piu' niente e il corso restava pagato e non guardato). Un ordine fatto PRIMA della diretta, a cui
        # e' gia' partita la nomina tardiva, entra nello stesso percorso dei solleciti, contando i giorni dalla FINE del corso:
        # promemoria alla scuola dopo 5 giorni, avviso al team dopo 10.
        prima = creato < fine
        if prima and "%s|%s|nomina-reg-tardiva" % (o["num"], o["sku"]) not in gia:
            continue                                   # ordine fatto PRIMA della diretta, senza nomina tardiva: lo segue l'audit
        eta = _ore_da(fine) if prima else _ore_da(creato)
        gg_promemoria, gg_team = (5, 10) if prima else (3, 7)
        v, _ = O.prepara(o, True)
        if not v or v.get("mancante"):
            continue
        nome = O.pulito(v["azienda"].get("name"))
        if eta >= gg_team * 24 and k2 not in gia:
            print("  [solleciti] registrazione %s %s: nessuna persona indicata dopo %d giorni" % (o["num"], o["sku"], gg_team))
            if not prova:
                O.avviso_interno("Registrazione acquistata, nessuna persona indicata: %s" % o["num"], [
                    "<b>%s</b> ha acquistato la registrazione di <b>%s</b> (ordine %s) ma dopo %d giorni non ha indicato nessuno." % (nome, v["corso"], o["num"], gg_team),
                    "Vale la pena una telefonata: la scuola ha pagato e non ha ancora ricevuto nessun link."])
                O.segna(k2)
        if eta >= gg_promemoria * 24 and k1 not in gia:
            dest, motivo = O.destinatari(v["azienda_id"], v.get("ordine"))
            print("  [solleciti] registrazione %s %s: promemoria alla scuola%s" % (o["num"], o["sku"], "" if dest else " (destinatari da decidere)"))
            if prova or not auto or not dest:
                continue
            agente = O.email_agente(o["deal"])
            cc = O.CC_FISSI + ([agente] if agente and agente not in O.CC_FISSI else [])
            dati = O.dati_email([v])
            dati["oggetto"] = "Promemoria: indicate chi guarda la registrazione del corso «%s»" % v["corso"]
            C.hs("/marketing/v3/transactional/single-email/send", {"emailId": O.EMAIL_NOMINA_REG, "message": {"to": dest[0][0],
                 "cc": [x for x in ([e for e, _ in dest[1:]] + cc) if x], "bcc": O.BCC}, "customProperties": dati}, "POST")
            O.segna(k1)


MANUALI = os.path.join(O.QUI, "solleciti_manuali.txt")


def solleciti_manuali(ordini, gia, auto, prova):
    """Sollecito a richiesta di Andrea (16/12/2026, ordine 2026EN21206 di IC Verona: 8 registrazioni, solleciti automatici
    gia' tutti partiti, nessuno nominato). Un numero d'ordine per riga in `solleciti_manuali.txt`: parte UNA e-mail sola per
    ordine, con tutti i corsi ancora senza nominati e un link nuovo per ciascuno (30 giorni da oggi per le registrazioni).
    Mittente no_reply@ dal relay HubSpot, risposte a info@, agente in copia. Una volta per riga (registro `ordine|sollecito_manuale`)."""
    try:
        voluti = [r.split("#")[0].split() for r in io.open(MANUALI, encoding="utf-8")]
    except FileNotFoundError:
        return
    # 21/12/2026: una seconda parola sulla riga (es. "2026EN21206 21dic") rende il sollecito ripetibile: chiave ordine|sollecito_manuale|21dic
    for v in [v for v in voluti if v]:
        num, chiave = v[0], "%s|sollecito_manuale" % v[0] + ("|%s" % v[1] if len(v) > 1 else "")
        if chiave in gia:
            continue
        righe = [o for o in ordini if o["num"] == num]
        if not righe:
            print("  [solleciti] manuale %s: ordine non trovato fra quelli degli ultimi 30 giorni" % num)
            continue
        voci = []
        for o in righe[:8]:
            v, perche = O.prepara(o, True)
            if not v or v.get("mancante"):
                continue
            if nominati(v["ev_id"], num) > 0:
                continue
            voci.append(v)
        if not voci:
            print("  [solleciti] manuale %s: tutti i corsi hanno gia' qualcuno nominato" % num)
            continue
        dest, motivo = O.destinatari(voci[0]["azienda_id"], voci[0].get("ordine"))
        if not dest:
            print("  [solleciti] manuale %s: destinatari da decidere (%s)" % (num, motivo))
            continue
        agente = O.email_agente(righe[0]["deal"])
        scuola = O.pulito(voci[0]["azienda"].get("name"))
        reg = all(v["finito"] for v in voci)
        oggetto = ("Promemoria: indicate chi guarda le registrazioni dei vostri corsi" if reg
                   else "Promemoria: indicate chi partecipa ai vostri corsi")
        print("  [solleciti] manuale %s: %d corsi senza nominati -> %s%s" % (num, len(voci), ", ".join(e for e, _ in dest),
              " [prova]" if prova or not auto else ""))
        if prova or not auto:
            continue
        _manda_sollecito([e for e, _ in dest], [agente] if agente else [], oggetto, scuola, voci, reg)
        O.segna(chiave)


def _manda_sollecito(a, cc, oggetto, scuola, voci, reg):
    import smtplib
    import ssl
    from email.message import EmailMessage
    from html import escape
    utente, pw = os.environ.get("SMTP_CORSI_USER"), os.environ.get("SMTP_CORSI_PASS")
    if not (utente and pw):
        raise RuntimeError("credenziali SMTP assenti")
    blu, verde = "#0E2A4D", "#06484b"
    corsi = "".join(
        "<tr><td style='padding:10px 0;border-bottom:1px solid #e3e8ef'><b>%s</b><br><span style='color:#5b6b7f;font-size:13px'>%s%s</span></td>"
        "<td style='padding:10px 0 10px 12px;border-bottom:1px solid #e3e8ef;text-align:right;white-space:nowrap'>"
        "<a href='%s' style='background:%s;color:#fff;text-decoration:none;padding:8px 14px;border-radius:6px;font-size:13px'>Indica chi</a></td></tr>"
        % (escape(v["corso"]), "diretta di " if v["finito"] else "", escape(v["quando"]), escape(v["link"], quote=True), verde) for v in voci)
    if reg:
        apertura = (("avete acquistato per la vostra scuola le registrazioni di %d corsi di formazione, ma finora non ci è arrivato "
                     "nessun nominativo: per questo nessun collega ha ancora ricevuto l'accesso." % len(voci)) if len(voci) > 1 else
                    "avete acquistato per la vostra scuola la registrazione di un corso di formazione, ma al momento non risulta indicato "
                    "nessuno che la guardi: per questo nessun collega ha l'accesso.")
        regole = ("Per ogni corso bastano nome, cognome ed e-mail di chi lo guarderà, anche in più riprese. Ogni persona indicata riceve "
                  "subito il proprio link personale alla registrazione, valido 30 giorni. I link qui sotto restano aperti per 30 giorni da oggi.")
    else:
        apertura = ("avete acquistato per la vostra scuola %d corsi di formazione, ma finora non ci è arrivato nessun nominativo." % len(voci))
        regole = "Per ogni corso bastano nome, cognome ed e-mail di chi partecipa: ognuno riceve subito il proprio link personale."
    html = ("<div style='font-family:Arial,sans-serif;font-size:15px;line-height:1.5;color:%s;max-width:620px'>"
            "<p>Buongiorno,</p><p>%s</p><p>%s</p>"
            "<table style='width:100%%;border-collapse:collapse;font-size:14px;margin:8px 0 16px 0'>%s</table>"
            "<p>Se chi segue i corsi usa un altro indirizzo e-mail, o se ci sono domande, basta rispondere a questa e-mail.</p>"
            "<p>A presto,<br>Spaggiari</p></div>") % (blu, apertura, regole, corsi)
    testo = "Buongiorno,\n\n%s\n\n%s\n\n%s\n\nA presto,\nSpaggiari" % (
        apertura.replace("<b>", "").replace("</b>", ""), regole, "\n".join("- %s: %s" % (v["corso"], v["link"]) for v in voci))
    m = EmailMessage()
    m["From"] = "Spaggiari <%s>" % C.MITTENTE
    m["To"] = ", ".join(a)
    if cc:
        m["Cc"] = ", ".join(cc)
    m["Reply-To"] = "info@spaggiari.eu"
    m["Subject"] = oggetto
    m.set_content(testo)
    m.add_alternative(html, subtype="html")
    s = smtplib.SMTP(C.SMTP_HOST, C.SMTP_PORTA, timeout=60)
    s.starttls(context=ssl.create_default_context())
    s.login(utente, pw)
    s.send_message(m, to_addrs=a + cc + list(O.BCC))
    s.quit()


RINNOVI = os.path.join(O.QUI, "rinnovi_registrazioni.txt")


def rinnovi_manuali(auto, prova):
    """Rinnovo del link personale alla registrazione a richiesta di Andrea (16/12/2026, IPSEOA Varnelli: Romina Pannelli,
    link di «Inventario» scaduto il 14/12). Righe `id_iscrizione|giorni  # nota` in `rinnovi_registrazioni.txt`: link personale
    nuovo con scadenza a N giorni da oggi, e-mail «Registrazione disponibile» da HubSpot alla persona iscritta (mai a un'altra).
    Una volta per riga (registro `RINNOVO|id_iscrizione|giorni`)."""
    import time
    import registrazioni_personali as P
    try:
        righe = [r.split("#")[0].strip() for r in io.open(RINNOVI, encoding="utf-8")]
    except FileNotFoundError:
        return
    gia = O.registro()
    for riga in [r for r in righe if r]:
        iid, _, gg = riga.partition("|")
        iid, gg = iid.strip(), int((gg or "7").strip())
        k = "RINNOVO|%s|%d" % (iid, gg)
        if k in gia:
            continue
        i = C.hs("/crm/v3/objects/%s/%s?properties=email,first_name,event_id,status" % (REG, iid)).get("properties", {})
        mail, ev = (i.get("email") or "").strip().lower(), i.get("event_id")
        if not mail or not ev or i.get("status") == "Canceled":
            print("  [rinnovi] iscrizione %s: dati mancanti o annullata" % iid)
            continue
        p = C.hs("/crm/v3/objects/%s/%s?properties=name,start_datetime,recording_link" % (EV, ev)).get("properties", {})
        if not p.get("recording_link"):
            print("  [rinnovi] iscrizione %s: l'evento %s non ha la registrazione" % (iid, ev))
            continue
        print("  [rinnovi] %s (%s): link nuovo per %d giorni%s" % (mail, p.get("name"), gg, " [prova]" if prova or not auto else ""))
        if prova or not auto:
            continue
        scad = int((time.time() + gg * 86400) * 1000)
        url, scad = P.link(iid, ev, scad)
        ini = O.ora_italiana(p["start_datetime"])
        r = C.hs("/marketing/v3/transactional/single-email/send", {"emailId": O.EMAIL_REG, "message": {"to": mail, "bcc": O.BCC},
                 "customProperties": {"nome": (i.get("first_name") or "").strip().title(), "evento": p["name"].replace("Corso | ", ""),
                                      "quando": "%s %d %s %d" % (O.GIORNI[ini.weekday()], ini.day, O.MESI[ini.month - 1], ini.year),
                                      "link": url}}, "POST")
        if "_err" in r:
            print("  [rinnovi] invio non riuscito (%s)" % r.get("_err"))
            continue
        iso = lambda ms: datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        C.hs("/crm/v3/objects/%s/%s" % (REG, iid), {"properties": {"registrazione_scadenza": iso(scad),
             "registrazione_link_inviato_il": iso(time.time() * 1000)}}, "PATCH")
        O.segna(k)


def registrazioni_vuote(ordini, gia, prova):
    """21/12/2026 (caso Soldo, ordine 2026EN21632, e Liceo Galilei 2026EN21255): il promemoria e l'avviso delle registrazioni partono
    una volta sola; se dopo la scuola non indica nessuno, o toglie chi aveva indicato (pulsante «Togli»), nessuno se ne accorgeva.
    Una volta al giorno: avviso interno con ogni registrazione pagata (corso svolto, nomina partita da almeno 3 giorni) che non ha
    oggi nessuna persona attiva. Registro `vuote_reg|AAAA-MM-GG`."""
    oggi = datetime.date.today().isoformat()
    if "vuote_reg|%s" % oggi in gia:
        return
    try:
        ordini = O.ordini_nuovi(90)                    # anche gli ordini oltre i 30 giorni del giro normale
    except Exception as e:
        print("  [solleciti] ordini a 90 giorni non letti (%s): uso quelli del giro" % type(e).__name__)
    per_ordine = {}
    for o in ordini:
        m = O.CORSO.match(o["sku"])
        if not m or m.group(2) == "I" or "%s|%s|inviato" % (o["num"], o["sku"]) not in gia:
            continue
        ev, _ = O.evento_per(m.group(1), crea=False, prova=True)
        if not ev:
            continue
        p = _leggi("/crm/v3/objects/%s/%s?properties=name,start_datetime,end_datetime,recording_link,annullato" % (EV, ev["id"]))["properties"]
        if p.get("annullato") == "true" or not p.get("recording_link") or _ore_a(p.get("end_datetime") or p["start_datetime"]) > 0:
            continue
        creato = _leggi("/crm/v3/objects/deals/%s?properties=createdate" % o["deal"])["properties"].get("createdate")
        if not creato or _ore_da(creato) < 72 or nominati(ev["id"], o["num"]) > 0:
            continue
        per_ordine.setdefault(o["num"], []).append(p.get("name") or o["sku"])
    print("  [solleciti] registrazioni pagate senza nessuno indicato: %d ordini" % len(per_ordine))
    if per_ordine and not prova:
        O.avviso_interno("Registrazioni pagate senza nessuno indicato (controllo quotidiano): %d ordini" % len(per_ordine), [
            "<b>%s</b>: %s" % (num, "; ".join(c)) for num, c in sorted(per_ordine.items())] + [
            "La scuola ha pagato ma oggi nessuno ha il link. Il promemoria automatico parte una volta sola: serve una telefonata, "
            "oppure il numero d'ordine in solleciti_manuali.txt (con un'etichetta se il sollecito e' gia' partito, es. «2026EN21206 21dic»)."])
    if not prova:
        O.segna("vuote_reg|%s" % oggi)


def solleciti(ordini, auto, prova):
    sollecito_anticipato(ordini, O.registro(), auto, prova)
    try:
        registrazioni_vuote(ordini, O.registro(), prova or not auto)
    except Exception as e:
        print("  ERRORE nel controllo delle registrazioni senza nominati: %s %s" % (type(e).__name__, str(e)[:160]))
    try:
        solleciti_manuali(ordini, O.registro(), auto, prova)
        rinnovi_manuali(auto, prova)
    except Exception as e:
        print("  ERRORE nei solleciti manuali: %s %s" % (type(e).__name__, str(e)[:160]))
    try:
        sollecito_registrazioni(ordini, O.registro(), auto, prova)
    except Exception as e:
        print("  ERRORE nel promemoria delle registrazioni: %s %s" % (type(e).__name__, str(e)[:160]))
    gia = O.registro()
    ora_ordine = {}
    senza = []                                  # per l'avviso interno
    for o in ordini:
        if "%s|%s|inviato" % (o["num"], o["sku"]) not in gia:
            continue                            # l'invito non e' ancora partito: niente promemoria
        base = O.CORSO.match(o["sku"]).group(1)
        ev, _ = O.evento_per(base, crea=False, prova=True)
        if not ev:
            continue
        p = ev["properties"] if "start_datetime" in ev["properties"] else C.hs(
            "/crm/v3/objects/%s/%s?properties=name,start_datetime,end_datetime,annullato" % (EV, ev["id"]))["properties"]
        if not p.get("start_datetime") or p.get("annullato") == "true":
            continue
        ore = _ore_a(p["start_datetime"])
        if ore <= 0 or ore > ORE_3G:
            continue
        if nominati(ev["id"], o["num"]) > 0:
            continue
        if o["deal"] not in ora_ordine:
            ora_ordine[o["deal"]] = _leggi("/crm/v3/objects/deals/%s?properties=createdate" % o["deal"])["properties"].get("createdate")
        eta_ordine = _ore_da(ora_ordine[o["deal"]]) if ora_ordine[o["deal"]] else 999
        k3, k1, a1, a6 = ("%s|%s|%s" % (o["num"], o["sku"], x) for x in ("sollecito3", "sollecito1", "allarme1", "allarme6"))
        v, _ = O.prepara(o, True)
        if not v or v.get("mancante"):
            continue
        da_mandare = None
        if ore <= ORE_1G and k1 not in gia and eta_ordine >= 6:
            da_mandare = k1
        elif ore <= ORE_3G and ore > ORE_1G and k3 not in gia and eta_ordine >= 24:
            da_mandare = k3
        # avvisi al team
        nome = O.pulito(v["azienda"].get("name"))
        if ore <= ORE_1G and not prova and auto:
            allerta_agente(o["deal"], v["azienda_id"], nome, [v], "%s|%s|allerta_agente_1g" % (o["num"], o["sku"]))
        if ore <= ORE_ALLARME and a6 not in gia:
            senza.append((a6, "<b>%s</b> · %s · %s · il corso inizia fra circa %d ore, la nomina si chiude 4 ore prima" % (nome, v["corso"], v["quando"], round(ore))))
        elif ore <= ORE_1G and a1 not in gia and ore > ORE_ALLARME:
            senza.append((a1, "<b>%s</b> · %s · %s · nessun partecipante indicato a meno di 24 ore dall'inizio" % (nome, v["corso"], v["quando"])))
        if not da_mandare:
            continue
        if not auto:
            print("  [solleciti] %s %s: promemoria da mandare (invio automatico spento)" % (o["num"], o["sku"]))
            continue
        dest, motivo = O.destinatari(v["azienda_id"], v.get("ordine"))
        if not dest:
            print("  [solleciti] %s %s: destinatari da decidere (%s)" % (o["num"], o["sku"], motivo))
            continue
        agente = O.email_agente(o["deal"])
        cc = O.CC_FISSI + ([agente] if agente and agente not in O.CC_FISSI else [])
        dati = O.dati_email([v])
        dati["oggetto"] = "Promemoria: corso «%s», indicare chi partecipa" % v["corso"]
        print("  [solleciti] %s %s -> %s (%s)%s" % (o["num"], o["sku"], ", ".join(e for e, _ in dest), "3 giorni" if da_mandare == k3 else "1 giorno", " [prova]" if prova else ""))
        if prova:
            continue
        corpo = {"emailId": EMAIL_PROMEMORIA, "message": {"to": dest[0][0], "cc": [x for x in ([e for e, _ in dest[1:]] + cc) if x], "bcc": O.BCC},
                 "customProperties": dati}
        C.hs("/marketing/v3/transactional/single-email/send", corpo, "POST")
        O.segna(da_mandare)
    if senza and not prova:
        righe = [r for _, r in senza]
        O.avviso_interno("Corsi in diretta senza partecipanti indicati", righe + [
            "La scuola ha ricevuto l'invito con il link di nomina. Se serve si puo' indicare qualcuno a mano dalla funzione di nomina."])
        for k, _ in senza:
            O.segna(k)


if __name__ == "__main__":
    prova = "--prova" in sys.argv
    solleciti(O.ordini_nuovi(60), os.environ.get("CORSI_INVIO_AUTOMATICO") == "1", prova)
    O.spedisci_riepilogo()
