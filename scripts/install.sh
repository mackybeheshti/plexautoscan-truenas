#!/bin/bash

echo "PlexAutoScan Installation Script"
echo "================================"

# Check if Python 3.11+ is installed
python_version=$(python3 --version 2>&1 | grep -Po '(?<=Python )\d+\.\d+')
required_version="3.11"

if [ "$(printf '%s\n' "$required_version" "$python_version" | sort -V | head -n1)" != "$required_version" ]; then
    echo "Error: Python 3.11+ is required (found $python_version)"
    exit 1
fi

# Create necessary directories
echo "Creating directories..."
mkdir -p logs config data

# Install Python dependencies
echo "Installing Python dependencies..."
pip3 install -r app/requirements.txt

# Copy default config if not exists
if [ ! -f "config/plexautoscan_config.json" ]; then
    echo "Creating configuration file..."
    cp app/config/default_config.json config/plexautoscan_config.json
    echo "Please edit config/plexautoscan_config.json with your settings"
fi

echo ""
echo "Installation complete!"
echo "To start the service: python3 app/plexautoscan_service.py --service"
echo "To start the web interface: python3 app/webapp.py"
