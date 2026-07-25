#!/bin/bash
# AgroConnect - Startup Script

echo "========================================="
echo "  AgroConnect - Smart Agriculture Market"
echo "========================================="
echo ""

# Load .env if present
if [ -f .env ]; then
    export $(grep -v '^#' .env | xargs)
    echo "✓ Loaded .env"
fi

# Check API key
if [ -z "$OWM_API_KEY" ] || [ "$OWM_API_KEY" = "your_openweathermap_api_key_here" ]; then
    echo "⚠  WARNING: OWM_API_KEY not set — weather will use demo/mock data"
    echo "   Get a free key at: https://openweathermap.org/api"
    echo "   Then: export OWM_API_KEY=your_key  or add it to .env"
else
    echo "✓ OpenWeatherMap API key loaded"
fi

echo ""
echo "Starting server at http://localhost:8000"
echo ""
echo "Demo accounts:"
echo "  Admin  : admin@agro.com  / admin123"
echo "  Farmer : ravi@agro.com   / farmer123"
echo "  Buyer  : priya@agro.com  / buyer123"
echo ""

uvicorn main:app --host 0.0.0.0 --port 8000 --reload
