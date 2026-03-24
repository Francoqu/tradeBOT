# 🤖 Binance Trading Bot

Bot de trading algorítmico para Binance con estrategia EMA50/200 + RSI(14), gestión de riesgo automática, soporte multi-símbolo, notificaciones Telegram y modo dry-run.

---

## 📁 Estructura del proyecto

```
bo_trading/
├── main.py          # Punto de entrada principal del bot
├── config.py        # Configuración (carga desde .env)
├── data_fetcher.py  # Datos OHLCV y balance desde Binance
├── strategy.py      # Lógica EMA50/200 + RSI(14)
├── risk_manager.py  # Tamaño de posición, SL/TP dinámico
├── executor.py      # Órdenes, posiciones por símbolo
├── notifier.py      # Notificaciones Telegram
├── analytics.py     # Reporte de P&L y backtesting
├── .env             # Tus credenciales (NO subir a Git)
├── .env.example     # Plantilla de configuración
├── requirements.txt # Dependencias
└── bot.log          # Log automático de trades
```

---

## ⚙️ Instalación

```bash
# 1. Instalar dependencias
pip install -r requirements.txt

# 2. Crear archivo de configuración
copy .env.example .env
```

Editar `.env` con tus datos:

```env
BINANCE_API_KEY=tu_api_key
BINANCE_API_SECRET=tu_api_secret
TELEGRAM_BOT_TOKEN=tu_token_telegram
TELEGRAM_CHAT_ID=tu_chat_id
DRY_RUN=true
SYMBOLS=BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT
```

> **Obtener API Keys de Binance:**
> 1. Ir a [Binance API Management](https://www.binance.com/en/my/settings/api-management)
> 2. Crear nueva API key, activar **Spot Trading**
> 3. Restringir a tu IP por seguridad

---

## 🚀 Cómo ejecutar

### Modo simulación (recomendado para empezar)
```bash
python main.py
```
Con `DRY_RUN=true` en `.env`, el bot analiza el mercado y simula trades sin dinero real.

### Modo real (⚠️ dinero real)
```env
# En .env:
DRY_RUN=false
```
```bash
python main.py
```

### Parar el bot
```
Ctrl+C   → Se detiene limpiamente al terminar el ciclo actual
```

---

## 📊 Estrategia de trading

| Señal | Condición |
|-------|-----------|
| **BUY**  | EMA50 > EMA200 (tendencia alcista) Y RSI entre 30–50 |
| **SELL** | EMA50 < EMA200 (tendencia bajista) Y RSI entre 50–70 |
| **HOLD** | Cualquier otra condición |

**Gestión de riesgo automática:**
- Riesgo por trade: 1% del capital disponible
- Stop Loss dinámico basado en ATR (fallback: 2% fijo)
- Take Profit: 1:2 (ratio riesgo:ganancia)
- Filtro de alta volatilidad: no opera si el rango reciente supera el 5%
- Máximo 1 posición abierta a la vez (configurable)

---

## 📈 Analytics — Ver ganancias y simulaciones

### Ver P&L de trades ejecutados
```bash
python analytics.py --pnl
```
Lee `bot.log` y muestra: trades, win rate, PnL total, mejor/peor trade.

### Simular estrategia con datos históricos
```bash
# Backtest básico (usa fechas del .env)
python analytics.py --backtest

# Rango de fechas personalizado
python analytics.py --backtest --start 2024-01-01 --end 2024-06-01

# Un solo símbolo
python analytics.py --backtest --symbol ETH/USDT

# Con capital pequeño ($10)
python analytics.py --backtest --capital 10

# Solo resumen, sin listar cada trade
python analytics.py --backtest --no-trades
```

---

## 🔔 Telegram

El bot envía mensajes automáticos cuando:
- 🚀 Se inicia
- 📈 Hay señal BUY o SELL
- ✅/❌ Se cierra una posición (con PnL)
- 💀 Ocurre un error crítico

Para obtener tu `CHAT_ID`: busca `@userinfobot` en Telegram y envíale un mensaje.

---

## ⚙️ Configuración multi-símbolo y capital bajo

```env
# Lista de pares (en orden de prioridad)
SYMBOLS=BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT

# Max posiciones abiertas simultáneas (1 = recomendado con < $20)
MAX_OPEN_POSITIONS=1

# Tamaño mínimo de orden en USDT (Binance mínimo ~$5)
MIN_TRADE_NOTIONAL=6.0
```

Si el balance es insuficiente para un trade, se registra en log:
```
[ETH/USDT] BUY → Skipped (insufficient capital: $4.80)
```

---

## 📋 Ejemplo de salida en consola

```
────────────────────────────────────────────────────────────
[2026-03-24 21:30:00 UTC] Cycle | Open positions: 0/1
────────────────────────────────────────────────────────────
  [BTC/USDT] ⏸️  HOLD | EMA50=70036 EMA200=70474 RSI=49.5
  [ETH/USDT] 📈 BUY  | EMA50=1845  EMA200=1900  RSI=42.1
    🔁 [DRY-RUN] BUY 0.002710 ETH/USDT @ 1845.0000
  [SOL/USDT] 📈 BUY  → Skipped (max 1 positions reached)
  [XRP/USDT] ⏸️  HOLD | EMA50=0.52 EMA200=0.55 RSI=46.8
```

---

## 🔒 Seguridad

- Las API keys **nunca** están hardcodeadas — solo en `.env`
- Agrega `.env` a tu `.gitignore` antes de subir el código
- Empieza siempre con `DRY_RUN=true` durante al menos 1–2 días
- Usa [Binance Testnet](https://testnet.binance.vision/) para probar órdenes reales sin dinero

---

## 📦 Dependencias

```
ccxt       — Conexión a Binance
pandas     — Manejo de datos OHLCV
ta         — Indicadores técnicos (EMA, RSI, ATR)
numpy      — Cálculos numéricos
requests   — Notificaciones Telegram
python-dotenv — Variables de entorno desde .env
```

```bash
pip install -r requirements.txt
```
