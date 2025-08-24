# PlexAutoScan for TrueNAS Scale

AI-powered Plex library scanner with intelligent content analysis, automated rating generation, and comprehensive content detection.

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![TrueNAS](https://img.shields.io/badge/TrueNAS-Scale%2025-green)
![Docker](https://img.shields.io/badge/docker-supported-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## Features

### AI-Powered Analysis
- **Explicit Content Detection**: Identifies adult content using AI analysis
- **Automated Rating Generation**: Creates MPAA-style ratings (G, PG, PG-13, R, NC-17)
- **Regional Content Detection**: Special detection for Iranian/Persian content
- **Smart Change Detection**: Only processes new/unprocessed movies

### Intelligent Processing
- **Label-Based System**: Uses Plex labels instead of overwriting ratings
- **Processing History**: Tracks analyzed movies to prevent duplicates
- **Exemption Management**: Mark movies as safe to skip analysis
- **Test/Live Modes**: Safe testing without modifying your library

### Web Dashboard
- Real-time scan monitoring
- Manual and scheduled scans
- Configuration management
- Live logs and statistics
- Connection status indicators

## Requirements

- **TrueNAS Scale**: Version 25 or newer
- **Plex Media Server**: Running in container/jail
- **Ollama**: Docker container with phi3:mini model
- **Python**: 3.11+ (included in TrueNAS)

## Installation

See [Installation Guide](docs/INSTALL.md) for detailed instructions.

## Configuration

Edit `app/config/default_config.json` with your settings:
- `plex_url`: Your Plex server URL
- `plex_token`: Your Plex authentication token
- `ollama_url`: Your Ollama AI service URL
- `model`: AI model to use (default: phi3:mini)

## Usage

### Web Interface
Access the dashboard at `http://YOUR_SERVER_IP:8585`

### Command Line
```bash
# Run single scan
python app/plexautoscan_service.py --run-once

# Run full library scan
python app/plexautoscan_service.py --full-scan

# Run as continuous service
python app/plexautoscan_service.py --service
eof
