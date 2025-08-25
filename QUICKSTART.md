# Quick Start Guide

## 1. Clone the Repository
```bash
git clone https://github.com/mackybeheshti/plexautoscan-truenas.git
cd plexautoscan-truenas
```

## 2. Test Connections
```bash
python3 scripts/test_connections.py
```

## 3. Run a Test Scan
```bash
./scripts/test_scan.sh
```

## 4. Start the Web Interface
```bash
python3 app/webapp.py
```
Then open: http://localhost:8585

## 5. Start Full Service
```bash
./scripts/start.sh
```
