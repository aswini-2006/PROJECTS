"""
AgroConnect - Agricultural Marketplace
Weather Flow: Frontend (GPS) → Backend → OpenWeatherMap API → Backend → UI
"""

from fastapi import FastAPI, Depends, HTTPException, status, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean, DateTime, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime, timedelta
import jwt
import bcrypt
import httpx
import asyncio
import json
import os
import time
from pathlib import Path

# ─────────────────────────────────────────────
# CONFIG  (load .env if present)
# ─────────────────────────────────────────────
try:
    from pathlib import Path as _P
    _env = _P(".env")
    if _env.exists():
        for _line in _env.read_text().splitlines():
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _, _v = _line.partition("=")
                os.environ.setdefault(_k.strip(), _v.strip())
except Exception:
    pass
SECRET_KEY = "agroconnect-secret-key-2024"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

# OpenWeatherMap API Key - stored ONLY in backend (never exposed to frontend)
OWM_API_KEY = os.getenv("OWM_API_KEY", "YOUR_OPENWEATHERMAP_API_KEY")
OWM_BASE_URL = "https://api.openweathermap.org/data/2.5/weather"

# Weather cache: {f"{lat},{lon}": {"data": {...}, "ts": timestamp}}
_weather_cache: dict = {}
CACHE_TTL_SECONDS = 600  # 10 minutes

# ─────────────────────────────────────────────
# DATABASE
# ─────────────────────────────────────────────
DATABASE_URL = "sqlite:///./agroconnect.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(String, default="farmer")      # farmer | buyer | admin
    phone = Column(String, nullable=True)
    location = Column(String, nullable=True)
    # GPS coordinates stored at registration / updated on login
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True, index=True)
    farmer_id = Column(Integer, nullable=False)
    name = Column(String, nullable=False)
    category = Column(String, nullable=False)
    quantity = Column(Float, nullable=False)
    unit = Column(String, default="kg")
    base_price = Column(Float, nullable=False)
    adjusted_price = Column(Float, nullable=True)
    description = Column(Text, nullable=True)
    is_available = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True, index=True)
    buyer_id = Column(Integer, nullable=False)
    product_id = Column(Integer, nullable=False)
    quantity = Column(Float, nullable=False)
    total_price = Column(Float, nullable=False)
    status = Column(String, default="pending")   # pending | confirmed | delivered
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)


# ─────────────────────────────────────────────
# APP
# ─────────────────────────────────────────────
app = FastAPI(title="AgroConnect", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

templates = Jinja2Templates(directory="templates")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ─────────────────────────────────────────────
# AUTH HELPERS
# ─────────────────────────────────────────────
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_token(data: dict) -> str:
    payload = data.copy()
    payload["exp"] = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


def get_current_user(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get("access_token") or (
        request.headers.get("Authorization", "").replace("Bearer ", "")
    )
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_token(token)
    user = db.query(User).filter(User.id == payload.get("user_id")).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


# ─────────────────────────────────────────────
# WEATHER ENGINE
# ─────────────────────────────────────────────
def _cache_key(lat: float, lon: float) -> str:
    return f"{round(lat, 3)},{round(lon, 3)}"


def _get_cached(lat: float, lon: float):
    key = _cache_key(lat, lon)
    entry = _weather_cache.get(key)
    if entry and (time.time() - entry["ts"]) < CACHE_TTL_SECONDS:
        return entry["data"]
    return None


def _set_cache(lat: float, lon: float, data: dict):
    _weather_cache[_cache_key(lat, lon)] = {"data": data, "ts": time.time()}


async def fetch_weather_from_owm(lat: float, lon: float) -> dict:
    """
    STRICT FLOW:
    Backend → OpenWeatherMap API → Backend (processes) → returns clean JSON
    Frontend NEVER calls OWM directly; it only calls /api/weather
    """
    # 1. Check cache first (10-minute TTL)
    cached = _get_cached(lat, lon)
    if cached:
        cached["cached"] = True
        return cached

    # 2. Call OpenWeatherMap
    params = {
        "lat": lat,
        "lon": lon,
        "appid": OWM_API_KEY,
        "units": "metric"
    }

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(OWM_BASE_URL, params=params)
            resp.raise_for_status()
            raw = resp.json()

        # 3. Process into clean, safe response (API key never leaves backend)
        data = {
            "temperature": round(raw["main"]["temp"], 1),
            "feels_like": round(raw["main"]["feels_like"], 1),
            "humidity": raw["main"]["humidity"],
            "condition": raw["weather"][0]["main"],
            "description": raw["weather"][0]["description"].title(),
            "wind_speed": round(raw["wind"]["speed"], 1),
            "city": raw.get("name", "Unknown"),
            "icon": raw["weather"][0]["icon"],
            "rain_alert": "rain" in raw["weather"][0]["main"].lower()
                          or "rain" in raw["weather"][0]["description"].lower(),
            "extreme_heat": raw["main"]["temp"] > 38,
            "cached": False,
            "source": "OpenWeatherMap"
        }

        # 4. Store in cache
        _set_cache(lat, lon, data)
        return data

    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            return _mock_weather(lat, lon, "Invalid API key – using demo data")
        raise HTTPException(status_code=502, detail=f"Weather API error: {e.response.status_code}")
    except Exception:
        # Graceful fallback to mock data
        return _mock_weather(lat, lon, "Weather API unavailable – using demo data")


def _mock_weather(lat: float, lon: float, note: str) -> dict:
    """Fallback mock weather when OWM is unavailable."""
    import math, random
    # Deterministic-ish based on lat/lon so it's stable
    seed = abs(int(lat * 100 + lon * 10)) % 4
    conditions = ["Clear", "Clouds", "Rain", "Haze"]
    temps = [34, 28, 22, 30]
    cond = conditions[seed]
    return {
        "temperature": temps[seed],
        "feels_like": temps[seed] + 2,
        "humidity": 60 + seed * 5,
        "condition": cond,
        "description": cond,
        "wind_speed": 3.5 + seed * 0.5,
        "city": "Demo Location",
        "icon": "01d",
        "rain_alert": cond == "Rain",
        "extreme_heat": temps[seed] > 38,
        "cached": False,
        "source": "demo",
        "note": note
    }


def ai_adjust_price(base_price: float, weather: dict) -> float:
    """AI pricing engine that incorporates weather signals."""
    multiplier = 1.0
    if weather.get("rain_alert"):
        multiplier += 0.12   # Rain → harvest disruption → +12%
    if weather.get("extreme_heat"):
        multiplier += 0.08   # Extreme heat → supply drop → +8%
    cond = weather.get("condition", "").lower()
    if "storm" in cond or "thunderstorm" in cond:
        multiplier += 0.20
    humidity = weather.get("humidity", 50)
    if humidity > 80:
        multiplier += 0.05   # High humidity → storage risk → small bump
    return round(base_price * multiplier, 2)


# ─────────────────────────────────────────────
# SCHEMAS
# ─────────────────────────────────────────────
class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    role: str = "farmer"
    phone: Optional[str] = None
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class LoginRequest(BaseModel):
    email: str
    password: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class ProductCreate(BaseModel):
    name: str
    category: str
    quantity: float
    unit: str = "kg"
    base_price: float
    description: Optional[str] = None


class UpdateLocationRequest(BaseModel):
    latitude: float
    longitude: float


# ─────────────────────────────────────────────
# PAGE ROUTES
# ─────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request})


@app.get("/admin", response_class=HTMLResponse)
async def admin_panel(request: Request):
    return templates.TemplateResponse("admin.html", {"request": request})


# ─────────────────────────────────────────────
# AUTH ROUTES
# ─────────────────────────────────────────────
@app.post("/api/register")
async def register(data: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == data.email).first():
        raise HTTPException(400, "Email already registered")
    user = User(
        name=data.name,
        email=data.email,
        hashed_password=hash_password(data.password),
        role=data.role,
        phone=data.phone,
        location=data.location,
        latitude=data.latitude,
        longitude=data.longitude,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_token({"user_id": user.id, "role": user.role})
    return {"token": token, "role": user.role, "name": user.name, "id": user.id}


@app.post("/api/login")
async def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email).first()
    if not user or not verify_password(data.password, user.hashed_password):
        raise HTTPException(401, "Invalid credentials")
    # Update GPS coords if provided at login
    if data.latitude and data.longitude:
        user.latitude = data.latitude
        user.longitude = data.longitude
        db.commit()
    token = create_token({"user_id": user.id, "role": user.role})
    return {
        "token": token,
        "role": user.role,
        "name": user.name,
        "id": user.id,
        "latitude": user.latitude,
        "longitude": user.longitude,
    }


@app.get("/api/me")
async def me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "name": current_user.name,
        "email": current_user.email,
        "role": current_user.role,
        "phone": current_user.phone,
        "location": current_user.location,
        "latitude": current_user.latitude,
        "longitude": current_user.longitude,
    }


@app.post("/api/update-location")
async def update_location(
    data: UpdateLocationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    current_user.latitude = data.latitude
    current_user.longitude = data.longitude
    db.commit()
    return {"status": "ok"}


# ─────────────────────────────────────────────
# ★ WEATHER ROUTE  (THE CRITICAL FLOW)
# ─────────────────────────────────────────────
# STRICT FLOW:
#   Frontend sends GPS coords → this endpoint
#   This endpoint calls OpenWeatherMap (API key hidden in backend)
#   Returns clean JSON to frontend
#   Frontend renders the UI cards
# ─────────────────────────────────────────────
@app.get("/api/weather")
async def get_weather(lat: float, lon: float):
    """
    Weather flow:
    1. Frontend (GPS) sends ?lat=X&lon=Y
    2. Backend calls OpenWeatherMap with secret API key
    3. Backend processes & returns safe JSON
    4. Frontend renders weather UI
    API key is NEVER exposed to the frontend.
    """
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        raise HTTPException(400, "Invalid coordinates")
    weather = await fetch_weather_from_owm(lat, lon)
    return weather


@app.get("/api/weather/farmer/{farmer_id}")
async def get_farmer_weather(
    farmer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Admin: fetch weather using a farmer's stored GPS coords."""
    if current_user.role != "admin":
        raise HTTPException(403, "Admin only")
    farmer = db.query(User).filter(User.id == farmer_id).first()
    if not farmer:
        raise HTTPException(404, "Farmer not found")
    if not farmer.latitude or not farmer.longitude:
        return {"error": "No location stored for this farmer"}
    weather = await fetch_weather_from_owm(farmer.latitude, farmer.longitude)
    return {**weather, "farmer_name": farmer.name, "farmer_location": farmer.location}


# ─────────────────────────────────────────────
# PRODUCT ROUTES
# ─────────────────────────────────────────────
@app.post("/api/products")
async def create_product(
    data: ProductCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ("farmer", "admin"):
        raise HTTPException(403, "Farmers only")

    # Fetch weather to adjust price
    weather = {}
    if current_user.latitude and current_user.longitude:
        try:
            weather = await fetch_weather_from_owm(current_user.latitude, current_user.longitude)
        except Exception:
            pass

    adjusted = ai_adjust_price(data.base_price, weather) if weather else data.base_price

    product = Product(
        farmer_id=current_user.id,
        name=data.name,
        category=data.category,
        quantity=data.quantity,
        unit=data.unit,
        base_price=data.base_price,
        adjusted_price=adjusted,
        description=data.description,
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return {
        "id": product.id,
        "name": product.name,
        "adjusted_price": product.adjusted_price,
        "weather_used": bool(weather),
    }


@app.get("/api/products")
async def list_products(db: Session = Depends(get_db)):
    products = db.query(Product).filter(Product.is_available == True).all()
    result = []
    for p in products:
        farmer = db.query(User).filter(User.id == p.farmer_id).first()
        result.append({
            "id": p.id,
            "name": p.name,
            "category": p.category,
            "quantity": p.quantity,
            "unit": p.unit,
            "base_price": p.base_price,
            "adjusted_price": p.adjusted_price or p.base_price,
            "description": p.description,
            "farmer_name": farmer.name if farmer else "Unknown",
            "farmer_location": farmer.location if farmer else "",
        })
    return result


@app.get("/api/my-products")
async def my_products(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    products = db.query(Product).filter(Product.farmer_id == current_user.id).all()
    return [
        {
            "id": p.id, "name": p.name, "category": p.category,
            "quantity": p.quantity, "unit": p.unit,
            "base_price": p.base_price, "adjusted_price": p.adjusted_price,
            "description": p.description, "is_available": p.is_available,
        }
        for p in products
    ]


@app.delete("/api/products/{product_id}")
async def delete_product(
    product_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    p = db.query(Product).filter(Product.id == product_id).first()
    if not p:
        raise HTTPException(404, "Not found")
    if p.farmer_id != current_user.id and current_user.role != "admin":
        raise HTTPException(403, "Forbidden")
    db.delete(p)
    db.commit()
    return {"status": "deleted"}


# ─────────────────────────────────────────────
# ORDER ROUTES
# ─────────────────────────────────────────────
@app.post("/api/orders")
async def place_order(
    product_id: int,
    quantity: float,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    p = db.query(Product).filter(Product.id == product_id, Product.is_available == True).first()
    if not p:
        raise HTTPException(404, "Product not available")
    if quantity > p.quantity:
        raise HTTPException(400, "Insufficient stock")
    total = round((p.adjusted_price or p.base_price) * quantity, 2)
    order = Order(
        buyer_id=current_user.id,
        product_id=product_id,
        quantity=quantity,
        total_price=total,
    )
    p.quantity -= quantity
    if p.quantity <= 0:
        p.is_available = False
    db.add(order)
    db.commit()
    db.refresh(order)
    return {"order_id": order.id, "total_price": total, "status": order.status}


@app.get("/api/my-orders")
async def my_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    orders = db.query(Order).filter(Order.buyer_id == current_user.id).all()
    result = []
    for o in orders:
        p = db.query(Product).filter(Product.id == o.product_id).first()
        result.append({
            "order_id": o.id,
            "product_name": p.name if p else "Deleted",
            "quantity": o.quantity,
            "total_price": o.total_price,
            "status": o.status,
            "date": o.created_at.isoformat(),
        })
    return result


# ─────────────────────────────────────────────
# ADMIN ROUTES
# ─────────────────────────────────────────────
@app.get("/api/admin/users")
async def admin_users(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "admin":
        raise HTTPException(403, "Admin only")
    users = db.query(User).all()
    return [
        {
            "id": u.id, "name": u.name, "email": u.email,
            "role": u.role, "location": u.location,
            "latitude": u.latitude, "longitude": u.longitude,
            "is_active": u.is_active,
            "created_at": u.created_at.isoformat(),
        }
        for u in users
    ]


@app.get("/api/admin/stats")
async def admin_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "admin":
        raise HTTPException(403, "Admin only")
    return {
        "total_users": db.query(User).count(),
        "farmers": db.query(User).filter(User.role == "farmer").count(),
        "buyers": db.query(User).filter(User.role == "buyer").count(),
        "total_products": db.query(Product).count(),
        "active_products": db.query(Product).filter(Product.is_available == True).count(),
        "total_orders": db.query(Order).count(),
    }


# ─────────────────────────────────────────────
# SEED DATA
# ─────────────────────────────────────────────
def seed():
    db = SessionLocal()
    if db.query(User).count() == 0:
        admin = User(
            name="Admin", email="admin@agro.com",
            hashed_password=hash_password("admin123"),
            role="admin", location="New Delhi",
            latitude=28.6139, longitude=77.2090,
        )
        farmer = User(
            name="Ravi Kumar", email="ravi@agro.com",
            hashed_password=hash_password("farmer123"),
            role="farmer", location="Punjab",
            latitude=30.7333, longitude=76.7794,
        )
        buyer = User(
            name="Priya Singh", email="priya@agro.com",
            hashed_password=hash_password("buyer123"),
            role="buyer", location="Mumbai",
            latitude=19.0760, longitude=72.8777,
        )
        db.add_all([admin, farmer, buyer])
        db.commit()
        db.refresh(farmer)

        products = [
            Product(farmer_id=farmer.id, name="Wheat", category="Grain",
                    quantity=500, unit="kg", base_price=25.0, adjusted_price=27.5,
                    description="Premium quality wheat from Punjab"),
            Product(farmer_id=farmer.id, name="Basmati Rice", category="Grain",
                    quantity=200, unit="kg", base_price=80.0, adjusted_price=85.0,
                    description="Long grain aromatic basmati"),
            Product(farmer_id=farmer.id, name="Tomatoes", category="Vegetable",
                    quantity=100, unit="kg", base_price=30.0, adjusted_price=33.0,
                    description="Fresh farm tomatoes"),
        ]
        db.add_all(products)
        db.commit()
    db.close()


seed()
