"""Cassure disciplinee - bot du Defi Strategies IA, sur ALPACA PAPER (argent fictif).

Signaux : bougies 4 h BTC/USDT publiques de Binance. Ordres : BTC/USD chez Alpaca Paper.
L'adresse ci-dessous est celle du compte de demonstration : ne pas la modifier.

  python bot.py test       verifie les cles avec un mini achat/vente fictif
  python bot.py backtest   teste la strategie sur environ 2 ans d'historique
  python bot.py            fait avancer le defi (lance chaque heure par GitHub)
"""
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal

# --- Regles figees du defi ---
SYMBOLE = "BTCUSDT"
CAPITAL = 200.0
DEBUT = "2026-12-31T12:00:00+00:00"   # 13 h a Paris
FIN = "2027-01-30T12:00:00+00:00"     # 30 jours plus tard
FRAIS = 0.001            # 0,1 % par ordre
N_ENTREE, N_SORTIE, N_EMA, N_ATR = 20, 10, 100, 14
MULT_ATR = 2.0
RISQUE, RISQUE_REDUIT = 0.015, 0.0075
PERTES_AVANT_REDUCTION = 3
DRAWDOWN_MAX = 0.10

H4 = 4 * 3600 * 1000
URL = "https://data-api.binance.vision/api/v3/klines"
ETAT, JOURNAL, TABLEAU = "etat.json", "journal.csv", "TABLEAU.md"
COLONNES = ["entree_utc", "sortie_utc", "sens", "quantite_btc", "position_usd",
            "risque_usd", "prix_entree", "stop", "prix_sortie", "motif_sortie",
            "resultat_net_usd", "resultat_R", "capital_apres"]


def ms(iso):
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def date(t):
    return datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def telecharger(fin=None):
    url = f"{URL}?symbol={SYMBOLE}&interval=4h&limit=1000"
    if fin:
        url += f"&endTime={fin}"
    for essai in range(4):
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                lignes = json.load(r)
            break
        except OSError:
            if essai == 3:
                raise
            time.sleep(5 * (essai + 1))
    maintenant = int(time.time() * 1000)
    # Seules les bougies terminees sont gardees.
    return [dict(t=int(x[0]), o=float(x[1]), h=float(x[2]), l=float(x[3]), c=float(x[4]))
            for x in lignes if int(x[0]) + H4 <= maintenant]


def indicateurs(b):
    """Ajoute a chaque bougie EMA, ATR (Wilder), plus haut et plus bas precedents."""
    ema = atr = None
    trs = []
    for i, x in enumerate(b):
        if i + 1 == N_EMA:
            ema = sum(y["c"] for y in b[:N_EMA]) / N_EMA
        elif i + 1 > N_EMA:
            ema += (x["c"] - ema) * 2 / (N_EMA + 1)
        if i:
            p = b[i - 1]["c"]
            tr = max(x["h"] - x["l"], abs(x["h"] - p), abs(x["l"] - p))
            if atr is None:
                trs.append(tr)
                if len(trs) == N_ATR:
                    atr = sum(trs) / N_ATR
            else:
                atr = (atr * (N_ATR - 1) + tr) / N_ATR
        x["ema"], x["atr"] = ema, atr
        x["haut"] = max(y["h"] for y in b[i - N_ENTREE:i]) if i >= N_ENTREE else None
        x["bas"] = min(y["l"] for y in b[i - N_SORTIE:i]) if i >= N_SORTIE else None
    return b


# ---------- Simulation, utilisee seulement par le mode backtest ----------

def etat_initial():
    return dict(cash=CAPITAL, position=None, ordre=None, derniere=None,
                pertes_suite=0, sommet=CAPITAL, drawdown_max=0.0, valeur=CAPITAL,
                prix=None, arrete=False, termine=False, temoin_btc=None,
                temoin_valeur=CAPITAL)


def vendre(e, trades, prix, t, motif):
    p = e["position"]
    recette = p["qte"] * prix * (1 - FRAIS)
    e["cash"] += recette
    net = recette - p["cout"]
    e["pertes_suite"] = e["pertes_suite"] + 1 if net < 0 else 0
    trades.append(dict(zip(COLONNES, [
        date(p["t"]), date(t), "LONG", f"{p['qte']:.8f}", f"{p['qte'] * p['prix']:.2f}",
        f"{p['risque']:.2f}", f"{p['prix']:.2f}", f"{p['stop']:.2f}", f"{prix:.2f}", motif,
        f"{net:.2f}", f"{net / p['risque']:.2f}", f"{e['cash']:.2f}"])))
    e["position"] = None


def traiter(e, x, fin, trades):
    """Fait avancer la simulation d'une bougie terminee."""
    if e["temoin_btc"] is None:
        e["temoin_btc"] = CAPITAL / (x["o"] * (1 + FRAIS))

    # 1. Ordre decide a la cloture precedente, execute a l'ouverture.
    ordre, e["ordre"] = e["ordre"], None
    if ordre and ordre["type"] == "vente" and e["position"]:
        vendre(e, trades, x["o"], x["t"], ordre["motif"])
    elif ordre and ordre["type"] == "achat" and not e["position"]:
        taux = RISQUE_REDUIT if e["pertes_suite"] >= PERTES_AVANT_REDUCTION else RISQUE
        distance = MULT_ATR * ordre["atr"]
        qte = min(e["cash"] * taux / distance, e["cash"] / (x["o"] * (1 + FRAIS)))
        cout = qte * x["o"] * (1 + FRAIS)
        e["cash"] -= cout
        e["position"] = dict(t=x["t"], qte=qte, prix=x["o"], stop=x["o"] - distance,
                             cout=cout, risque=qte * distance)

    # 2. Stop. Si le marche ouvre sous le stop, on subit le prix d'ouverture.
    if e["position"] and x["l"] <= e["position"]["stop"]:
        vendre(e, trades, min(x["o"], e["position"]["stop"]), x["t"], "stop")

    # 3. Fin du defi : tout est vendu.
    if x["t"] + H4 >= fin:
        if e["position"]:
            vendre(e, trades, x["c"], x["t"] + H4, "fin du defi")
        e["termine"] = True

    # 4. Valeur du compte et drawdown.
    e["valeur"] = e["cash"] + (e["position"]["qte"] * x["c"] if e["position"] else 0)
    e["temoin_valeur"] = e["temoin_btc"] * x["c"]
    e["sommet"] = max(e["sommet"], e["valeur"])
    dd = 1 - e["valeur"] / e["sommet"]
    e["drawdown_max"] = max(e["drawdown_max"], dd)
    e["prix"], e["derniere"] = x["c"], x["t"]
    if e["termine"]:
        return
    if dd >= DRAWDOWN_MAX and not e["arrete"]:
        e["arrete"] = True
        if e["position"]:
            e["ordre"] = dict(type="vente", motif="drawdown max")
    if e["arrete"]:
        return

    # 5. Decision a la cloture, pour la bougie suivante.
    if e["position"]:
        if x["c"] < x["bas"]:
            e["ordre"] = dict(type="vente", motif="cassure basse")
    elif x["c"] > x["haut"] and x["c"] > x["ema"]:
        e["ordre"] = dict(type="achat", atr=x["atr"])


def simuler(bougies, e, debut, fin):
    trades = []
    for x in bougies:
        if x["t"] < debut or x["ema"] is None:
            continue
        if e["derniere"] is not None:
            if x["t"] <= e["derniere"]:
                continue
            if x["t"] != e["derniere"] + H4:
                raise SystemExit(f"Bougie manquante avant {date(x['t'])} : arret par securite.")
        if e["termine"]:
            break
        traiter(e, x, fin, trades)
    return trades


def stats(trades):
    nets = [float(t["resultat_net_usd"]) for t in trades]
    gains, pertes = sum(n for n in nets if n > 0), -sum(n for n in nets if n < 0)
    return dict(n=len(nets),
                reussite=f"{100 * sum(n > 0 for n in nets) / len(nets):.0f} %" if nets else "-",
                pf=f"{gains / pertes:.2f}" if pertes else "-")


def backtest():
    b, fin = [], None
    for _ in range(5):
        lot = telecharger(fin)
        if not lot:
            break
        b, fin = lot + b, lot[0]["t"] - 1
    indicateurs(b)
    debut, fin = b[N_EMA]["t"], b[-1]["t"] + H4
    e = etat_initial()
    trades = simuler(b, e, debut, fin)
    s = stats(trades)
    print(f"Periode : {date(debut)} -> {date(fin)} UTC")
    print(f"Strategie : {e['valeur']:.2f} $ ({100 * (e['valeur'] / CAPITAL - 1):+.1f} %)")
    print(f"Temoin    : {e['temoin_valeur']:.2f} $ ({100 * (e['temoin_valeur'] / CAPITAL - 1):+.1f} %)")
    print(f"Drawdown max : {100 * e['drawdown_max']:.1f} %  | arrete avant la fin : {e['arrete']}")
    print(f"Trades : {s['n']} | reussite : {s['reussite']} | profit factor : {s['pf']}")


# ---------- Alpaca Paper ----------

ALPACA = "https://paper-api.alpaca.markets"
ALPACA_PRIX = "https://data.alpaca.markets/v1beta3/crypto/us/latest/orderbooks?symbols=BTC/USD"
PAIRE = "BTC/USD"
MARGE_LIMITE = 0.01      # le stop-limite accepte jusqu'a 1 % sous le stop
FINIS = {"filled", "canceled", "expired", "rejected"}
DECISIONS = "decisions.csv"
COL_DECISIONS = ["bougie_utc", "cloture", "haut_20", "bas_10", "ema_100", "atr_14", "decision"]


class ErreurAlpaca(Exception):
    def __init__(self, code, message):
        super().__init__(f"Alpaca {code} : {message}")
        self.code = code


def requete(methode, url, corps=None):
    cle, secret = os.environ.get("ALPACA_KEY"), os.environ.get("ALPACA_SECRET")
    if not cle or not secret:
        raise SystemExit("Cles absentes : ajoute ALPACA_KEY et ALPACA_SECRET dans les Secrets GitHub.")
    r = urllib.request.Request(
        url, method=methode, data=json.dumps(corps).encode() if corps else None,
        headers={"APCA-API-KEY-ID": cle.strip(), "APCA-API-SECRET-KEY": secret.strip(),
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=20) as rep:
        texte = rep.read()
    return json.loads(texte) if texte else None


def api(methode, chemin, corps=None):
    """Les nouvelles tentatives sont sans danger : chaque ordre a un identifiant unique."""
    url = chemin if chemin.startswith("https://") else ALPACA + chemin
    for essai in range(4):
        try:
            return requete(methode, url, corps)
        except urllib.error.HTTPError as err:
            if err.code != 429 and err.code < 500 or essai == 3:
                raise ErreurAlpaca(err.code, err.read().decode(errors="replace")[:300])
        except OSError:
            if essai == 3:
                raise
        time.sleep(3 * (essai + 1))


def carnet():
    """Meilleurs prix de vente et d'achat (bid, ask)."""
    c = api("GET", ALPACA_PRIX)["orderbooks"][PAIRE]
    return max(float(x["p"]) for x in c["b"]), min(float(x["p"]) for x in c["a"])


def btc_disponible():
    for p in api("GET", "/v2/positions"):
        if p["symbol"].replace("/", "") == "BTCUSD":
            return Decimal(p["qty"]), Decimal(p.get("qty_available") or p["qty"])
    return Decimal(0), Decimal(0)


def arrondi(valeur, pas):
    return (Decimal(str(valeur)) / Decimal(pas)).to_integral_value(ROUND_DOWN) * Decimal(pas)


def chercher(ident):
    try:
        return api("GET", "/v2/orders:by_client_order_id?client_order_id=" + urllib.parse.quote(ident))
    except ErreurAlpaca as err:
        if err.code == 404:
            return None
        raise


def placer(base, corps, deja_comptes=()):
    """Envoie un ordre une seule fois, meme si le bot a ete coupe en plein envoi."""
    for k in range(50):
        ident = f"{base}-{k}"
        o = chercher(ident)
        if o is None:
            try:
                return api("POST", "/v2/orders", dict(corps, symbol=PAIRE, client_order_id=ident))
            except ErreurAlpaca:
                o = chercher(ident)  # recu malgre une reponse perdue ?
                if o is None:
                    raise
                return o
        mort = o["status"] in FINIS and not float(o["filled_qty"] or 0)
        if o["id"] not in deja_comptes and not mort:
            return o
    raise RuntimeError("Trop de tentatives pour " + base)


def attendre(ident, secondes=40):
    fin = time.time() + secondes
    while True:
        o = api("GET", "/v2/orders/" + ident)
        if o["status"] in FINIS or time.time() > fin:
            return o
        time.sleep(2)


def terminer(ident):
    """Annule l'ordre s'il est encore ouvert et renvoie son etat final."""
    o = api("GET", "/v2/orders/" + ident)
    if o["status"] not in FINIS:
        try:
            api("DELETE", "/v2/orders/" + ident)
        except ErreurAlpaca as err:
            if err.code not in (404, 422):
                raise
        o = attendre(ident)
        if o["status"] not in FINIS:
            raise RuntimeError("Ordre impossible a annuler pour l'instant.")
    return o


def rempli(o):
    return float(o["filled_qty"] or 0), float(o["filled_avg_price"] or 0)


# ---------- Defi en direct ----------

def etat_direct():
    return dict(plateforme="alpaca-paper", cash=CAPITAL, position=None, derniere=None,
                pertes_suite=0, sommet=CAPITAL, drawdown_max=0.0, valeur=CAPITAL, prix=None,
                arrete=False, termine=False, temoin_btc=None, temoin_valeur=CAPITAL)


def sauver(e):
    with open(ETAT, "w", encoding="utf-8") as f:
        json.dump(e, f, indent=2)


def ajouter(fichier, colonnes, ligne):
    nouveau = not os.path.exists(fichier)
    with open(fichier, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, colonnes)
        if nouveau:
            w.writeheader()
        if ligne:
            w.writerow(ligne)


def compter(e, o):
    """Ajoute une seule fois la quantite vendue par un ordre."""
    p, (q, prix) = e["position"], rempli(o)
    if o["id"] not in p["comptes"]:
        p["comptes"].append(o["id"])
        if q:
            p["ventes"].append([q, prix])


def enregistrer_sortie(e, motif):
    p = e["position"]
    vendu = sum(q for q, _ in p["ventes"])
    if vendu:
        prix = sum(q * x for q, x in p["ventes"]) / vendu
    else:
        prix, motif = carnet()[0], motif + " (position absente chez Alpaca)"
    # Frais du defi (0,1 %) appliques par le bot, identiques pour tous les participants.
    net = p["qte"] * (prix * (1 - FRAIS) - p["prix"] * (1 + FRAIS))
    e["cash"] += net
    e["pertes_suite"] = e["pertes_suite"] + 1 if net < 0 else 0
    ajouter(JOURNAL, COLONNES, dict(zip(COLONNES, [
        p["entree"], date(time.time() * 1000), "LONG", f"{p['qte']:.8f}",
        f"{p['qte'] * p['prix']:.2f}", f"{p['risque']:.2f}", f"{p['prix']:.2f}",
        f"{p['stop']:.2f}", f"{prix:.2f}", motif, f"{net:.2f}",
        f"{net / p['risque']:.2f}", f"{e['cash']:.2f}"])))
    e["position"] = None
    sauver(e)
    print(f"Sortie ({motif}) a {prix:.2f} $, resultat {net:+.2f} $")


def recuperer(e, sorte):
    """Retrouve les ordres envoyes juste avant une coupure du bot."""
    p, k = e["position"], 0
    while (o := chercher(f"defi-{p['t']}-{sorte}-{k}")) is not None:
        if o["id"] not in p["comptes"]:
            compter(e, terminer(o["id"]))
        k += 1


def cloturer(e, motif):
    p = e["position"]
    motif = p["motif"] = p.get("motif") or motif
    sauver(e)
    if p["stop_id"]:
        compter(e, terminer(p["stop_id"]))
        p["stop_id"] = None
        sauver(e)
    recuperer(e, "stop")
    recuperer(e, "vente")
    sauver(e)
    for _ in range(6):
        _, dispo = btc_disponible()
        if dispo <= Decimal("0.000001"):
            break
        o = placer(f"defi-{p['t']}-vente", dict(side="sell", type="market", time_in_force="gtc",
                                              qty=str(dispo)), p["comptes"])
        attendre(o["id"])
        compter(e, terminer(o["id"]))
        sauver(e)
    else:
        raise RuntimeError("Vente incomplete, nouvelle tentative au prochain passage.")
    enregistrer_sortie(e, motif)


def poser_stop(e, actif):
    p = e["position"]
    for _ in range(10):
        total, dispo = btc_disponible()
        if dispo > 0:
            break
        time.sleep(2)
    if total <= Decimal("0.000001"):
        return cloturer(e, "stop")
    pas = actif.get("price_increment") or "0.01"
    try:
        o = placer(f"defi-{p['t']}-stop", dict(
            side="sell", type="stop_limit", time_in_force="gtc", qty=str(dispo),
            stop_price=str(arrondi(p["stop"], pas)),
            limit_price=str(arrondi(p["stop"] * (1 - MARGE_LIMITE), pas))), p["comptes"])
        p["stop_id"] = o["id"]
        sauver(e)
        if attendre(o["id"], 4)["status"] == "rejected":
            raise ErreurAlpaca(0, "stop rejete")
    except ErreurAlpaca as err:
        print("Stop impossible, fermeture immediate :", err)
        cloturer(e, "stop refuse")


def surveiller(e, actif):
    """Verifie a chaque passage que la position est bien protegee."""
    p = e["position"]
    if p.get("motif"):  # fermeture commencee au passage precedent
        return cloturer(e, p["motif"])
    if p["stop_id"]:
        o = api("GET", "/v2/orders/" + p["stop_id"])
        if o["status"] == "filled":
            compter(e, o)
            p["stop_id"] = None
            return cloturer(e, "stop")
        if o["status"] in FINIS:
            compter(e, o)
            p["stop_id"] = None
            sauver(e)
    if carnet()[0] <= p["stop"]:
        return cloturer(e, "stop")
    if not p["stop_id"]:
        poser_stop(e, actif)


def acheter(e, x, actif):
    base = f"defi-{x['t']}-achat"
    if btc_disponible()[0] > Decimal("0.000001") and not chercher(base + "-0"):
        raise RuntimeError("Du BTC inconnu est present sur le compte Alpaca : achat bloque.")
    ask = carnet()[1]
    taux = RISQUE_REDUIT if e["pertes_suite"] >= PERTES_AVANT_REDUCTION else RISQUE
    distance = MULT_ATR * x["atr"]
    voulu = min(e["cash"] * taux / distance, 0.995 * e["cash"] / (ask * (1 + FRAIS)))
    qte = arrondi(voulu, actif.get("min_trade_increment") or "0.0001")
    if qte <= 0 or qte < Decimal(actif.get("min_order_size") or "0"):
        return "achat ignore : taille trop petite"
    o = placer(base, dict(side="buy", type="market", time_in_force="gtc", qty=str(qte)))
    attendre(o["id"])
    q, prix = rempli(terminer(o["id"]))
    if not q:
        return "achat non execute"
    e["position"] = dict(t=x["t"], entree=date(time.time() * 1000), qte=q, prix=prix,
                         stop=prix - distance, risque=q * distance, stop_id=None,
                         ventes=[], comptes=[])
    sauver(e)
    print(f"Achat de {q} BTC a {prix:.2f} $")
    poser_stop(e, actif)
    return "ACHAT"


def evaluer(e):
    bid = carnet()[0]
    p = e["position"]
    e["prix"] = bid
    e["valeur"] = e["cash"] + (p["qte"] * (bid - p["prix"] * (1 + FRAIS)) if p else 0)
    e["temoin_valeur"] = e["temoin_btc"] * bid
    e["sommet"] = max(e["sommet"], e["valeur"])
    dd = 1 - e["valeur"] / e["sommet"]
    e["drawdown_max"] = max(e["drawdown_max"], dd)
    return dd


def avancer(e, actif, maintenant):
    if e["temoin_btc"] is None:
        e["temoin_btc"] = CAPITAL / (carnet()[1] * (1 + FRAIS))
    if e["position"]:
        surveiller(e, actif)
    if maintenant >= ms(FIN):
        if e["position"]:
            cloturer(e, "fin du defi")
        evaluer(e)
        e["termine"] = True
        return
    nouvelles = [x for x in indicateurs(telecharger())
                 if x["t"] >= ms(DEBUT) and (e["derniere"] is None or x["t"] > e["derniere"])]
    if nouvelles and evaluer(e) >= DRAWDOWN_MAX and not e["arrete"]:
        e["arrete"] = True
        if e["position"]:
            cloturer(e, "drawdown max")
    for x in nouvelles:
        decision = "rien"
        signal = x["c"] > x["haut"] and x["c"] > x["ema"]
        if e["arrete"]:
            decision = "arrete (drawdown)"
        elif e["position"]:
            decision = "conserver"
            if x["t"] > e["position"]["t"] and x["c"] < x["bas"]:
                cloturer(e, "cassure basse")
                decision = "VENTE"
        elif signal and x is nouvelles[-1]:
            decision = acheter(e, x, actif)
        elif signal:
            decision = "signal manque (bot en retard)"
        ajouter(DECISIONS, COL_DECISIONS, dict(zip(COL_DECISIONS, [
            date(x["t"])] + [f"{x[k]:.2f}" for k in ("c", "haut", "bas", "ema", "atr")] + [decision])))
        e["derniere"] = x["t"]
        sauver(e)
    evaluer(e)
    if not e["position"] and btc_disponible()[0] > Decimal("0.000001"):
        raise RuntimeError("Du BTC inconnu est present sur le compte Alpaca : verification necessaire.")


def lire_journal():
    if not os.path.exists(JOURNAL):
        return []
    with open(JOURNAL, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ecrire_tableau(e, alerte=None):
    s, p = stats(lire_journal()), e["position"]
    statut = ("Defi termine" if e["termine"] else "Arrete : drawdown de 10 % atteint" if e["arrete"]
              else f"En attente du depart ({date(ms(DEBUT))} UTC)" if e["temoin_btc"] is None else "En cours")
    pos = (f"{p['qte']:.6f} BTC achetes a {p['prix']:.2f} $, stop a {p['stop']:.2f} $"
           if p else "aucune")
    lignes = ["# Claude - Cassure disciplinee", "", "Compte de demonstration Alpaca, argent fictif.", ""]
    if alerte:
        lignes += [f"**ALERTE : {alerte}**", ""]
    lignes += [
        "| | |", "|---|---|", f"| Statut | {statut} |",
        f"| Dernier passage (UTC) | {date(time.time() * 1000)} |",
        f"| Prix BTC | {e['prix'] or '-'} |",
        f"| **Valeur du compte** | **{e['valeur']:.2f} $** ({100 * (e['valeur'] / CAPITAL - 1):+.2f} %) |",
        f"| Temoin (achat le jour 1) | {e['temoin_valeur']:.2f} $ ({100 * (e['temoin_valeur'] / CAPITAL - 1):+.2f} %) |",
        f"| Drawdown max | {100 * e['drawdown_max']:.2f} % |", f"| Position | {pos} |",
        f"| Trades clotures | {s['n']} |", f"| Taux de reussite | {s['reussite']} |",
        f"| Profit factor | {s['pf']} |", ""]
    with open(TABLEAU, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes))


def lancer():
    e = etat_direct()
    if os.path.exists(ETAT):
        with open(ETAT, encoding="utf-8") as f:
            lu = json.load(f)
        if lu.get("plateforme") == "alpaca-paper":
            e = lu
    ajouter(JOURNAL, COLONNES, None)
    ajouter(DECISIONS, COL_DECISIONS, None)
    alerte = None
    maintenant = time.time() * 1000
    try:
        api("GET", "/v2/account")
        if maintenant >= ms(DEBUT) and not e["termine"]:
            avancer(e, api("GET", "/v2/assets/BTCUSD"), maintenant)
    except Exception as err:
        alerte = f"{type(err).__name__} - {err}"
        raise
    finally:
        sauver(e)
        ecrire_tableau(e, alerte)
    print(f"Valeur : {e['valeur']:.2f} $")


def tester():
    """Mini aller-retour fictif : verifie toute la chaine avant le depart."""
    print(f"1. Binance (signaux) : OK, {len(telecharger())} bougies")
    compte = api("GET", "/v2/account")
    print(f"2. Compte Alpaca Paper : OK, solde fictif {float(compte['cash']):.2f} $")
    if float(compte["cash"]) < CAPITAL:
        raise SystemExit("Solde fictif inferieur a 200 $ : cree un nouveau compte paper.")
    actif = api("GET", "/v2/assets/BTCUSD")
    if not actif["tradable"]:
        raise SystemExit("BTC/USD n'est pas negociable sur ce compte.")
    if btc_disponible()[0]:
        raise SystemExit("Le compte contient deja du BTC : vends-le avant de lancer le test.")
    bid, ask = carnet()
    print(f"3. Prix BTC/USD : {bid:.2f} / {ask:.2f} $, ecart {100 * (ask / bid - 1):.3f} %")
    base = f"test-{int(time.time())}"
    pas = actif.get("min_trade_increment") or "0.0001"
    qte = max(arrondi(15 / ask, pas) + Decimal(pas), Decimal(actif.get("min_order_size") or "0"))
    o = placer(base + "-achat", dict(side="buy", type="market", time_in_force="gtc", qty=str(qte)))
    attendre(o["id"])
    q, prix = rempli(terminer(o["id"]))
    if not q:
        raise SystemExit("L'achat test n'a pas ete execute.")
    print(f"4. Achat fictif : OK, {q} BTC a {prix:.2f} $")
    stop, comptes = None, []
    try:
        time.sleep(2)
        pp = actif.get("price_increment") or "0.01"
        stop = placer(base + "-stop", dict(
            side="sell", type="stop_limit", time_in_force="gtc", qty=str(btc_disponible()[1]),
            stop_price=str(arrondi(prix * 0.9, pp)), limit_price=str(arrondi(prix * 0.89, pp))))
        if attendre(stop["id"], 4)["status"] == "rejected":
            raise SystemExit("Le stop a ete rejete.")
        print("5. Stop accepte : OK")
    finally:
        if stop:
            terminer(stop["id"])
        for _ in range(6):
            dispo = btc_disponible()[1]
            if dispo <= Decimal("0.000001"):
                break
            v = placer(base + "-vente", dict(side="sell", type="market", time_in_force="gtc",
                                             qty=str(dispo)), comptes)
            attendre(v["id"])
            comptes.append(terminer(v["id"])["id"])
    if btc_disponible()[0] > Decimal("0.000001"):
        raise SystemExit("La vente test est incomplete.")
    print(f"6. Vente fictive : OK\n\nTEST REUSSI : depart le {date(ms(DEBUT))} UTC.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "bot"
    {"bot": lancer, "test": tester, "backtest": backtest}[mode]()
