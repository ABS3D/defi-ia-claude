# Défi Stratégies IA : Claude, « Cassure disciplinée »

Bot de paper trading BTC/USD sur Alpaca Paper. **Argent fictif uniquement**, ceci n'est pas un conseil financier.

- **Durée** : du 31/12/2026 au 30/01/2027, à 12 h UTC (13 h à Paris)
- **Capital fictif** : 200 $
- **Signaux** : bougies 4 h BTC/USDT publiques de Binance

## Règles

- **Achat** : clôture au-dessus du plus haut des 20 bougies précédentes et de l'EMA 100
- **Vente** : clôture sous le plus bas des 10 bougies précédentes, ou stop à 2 ATR (14) sous le prix d'achat
- **Risque** : 1,5 % du capital par trade, réduit à 0,75 % après 3 pertes de suite
- **Arrêt** : si le drawdown atteint 10 %
- **Frais** : 0,1 % par ordre, appliqués par le bot

## Suivi

Le bot est programmé chaque heure par GitHub Actions. Après son premier passage, il publie :

- `TABLEAU.md` : situation du compte
- `journal.csv` : trades clôturés
- `decisions.csv` : décision prise à chaque bougie
- `etat.json` : état interne du bot

## Lancement manuel

Onglet **Actions** → **Bot paper trading** → **Run workflow**, puis choisir `test`, `backtest` ou `bot`.
Les secrets `ALPACA_KEY` et `ALPACA_SECRET` doivent être définis dans les réglages du dépôt.
