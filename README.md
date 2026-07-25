# 🌾 AgroConnect — Smart Agricultural Marketplace

A full-stack agricultural marketplace with real-time GPS-based weather integration,
AI-driven price adjustment, and a clean admin dashboard.

---

## ⚡ Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Set your OpenWeatherMap API key (free at openweathermap.org/api)
export OWM_API_KEY=your_key_here

# 3. Run
./run.sh
# or: uvicorn main:app --reload

# 4. Open http://localhost:8000
```

---

## 🔑 Demo Accounts

| Role   | Email              | Password  |
|--------|--------------------|-----------|
| Admin  | admin@agro.com     | admin123  |
| Farmer | ravi@agro.com      | farmer123 |
| Buyer  | priya@agro.com     | buyer123  |

---

## 🌤️ Weather Flow (Strictly Enforced)

```
📱 Browser GPS
     │
     ▼  (lat, lon via navigator.geolocation)
🔒 Backend  /api/weather?lat=X&lon=Y
     │
     ▼  (API key secret, never sent to frontend)
☁️  OpenWeatherMap API
     │
     ▼  (raw JSON processed & cleaned)
🔒 Backend  (applies rain_alert, extreme_heat flags)
     │
     ▼  (clean safe JSON)
📊 Frontend UI  (weather cards, alerts, price indicators)
```

### Fallback chain:
1. **GPS available** → use live coords
2. **GPS denied** → use stored lat/lon from DB (set at login/register)
3. **OWM API fails** → return deterministic mock data (no crash)

### Security:
- `OWM_API_KEY` lives **only in backend** (`os.getenv("OWM_API_KEY")`)
- Frontend **never** calls `openweathermap.org` directly
- API key is **never** included in any HTTP response

### Caching:
- Weather cached **10 minutes** per lat/lon pair (in-memory)
- Subsequent requests within TTL return cached data instantly

---

## 🤖 AI Price Engine

Weather signals automatically adjust product prices:

| Condition      | Price Adjustment |
|----------------|-----------------|
| Rain           | +12%            |
| Extreme Heat   | +8%             |
| High Humidity  | +5%             |
| Thunderstorm   | +20%            |
| Normal         | 0%              |

---

## 🏗️ Tech Stack

| Layer    | Technology                        |
|----------|-----------------------------------|
| Backend  | FastAPI, SQLAlchemy, SQLite       |
| Auth     | JWT (PyJWT) + bcrypt              |
| Weather  | OpenWeatherMap API (backend only) |
| Maps     | Leaflet.js + OpenStreetMap        |
| Frontend | HTML5, Bootstrap 5.3, Vanilla JS  |

---

## 📁 Project Structure

```
agroconnect/
├── main.py              # FastAPI backend + all API routes
├── requirements.txt     # Python dependencies
├── run.sh               # Startup script
├── .env.example         # Environment variable template
├── agroconnect.db       # SQLite database (auto-created)
└── templates/
    ├── index.html       # Auth page (login / register)
    ├── dashboard.html   # Farmer & Buyer dashboard
    └── admin.html       # Admin panel
```

---

## 🌐 API Endpoints

| Method | Endpoint                        | Description                          |
|--------|---------------------------------|--------------------------------------|
| POST   | /api/register                   | Register new user (stores GPS)       |
| POST   | /api/login                      | Login (updates GPS)                  |
| GET    | /api/me                         | Get current user profile             |
| GET    | /api/weather?lat=X&lon=Y        | ⭐ Weather (GPS → OWM → clean JSON) |
| GET    | /api/weather/farmer/{id}        | Admin: farmer's weather by stored GPS|
| POST   | /api/products                   | Add product (weather-adjusted price) |
| GET    | /api/products                   | List all products                    |
| GET    | /api/my-products                | Farmer's own products                |
| DELETE | /api/products/{id}              | Remove product                       |
| POST   | /api/orders                     | Place order                          |
| GET    | /api/my-orders                  | View my orders                       |
| GET    | /api/admin/users                | Admin: all users                     |
| GET    | /api/admin/stats                | Admin: platform statistics           |
