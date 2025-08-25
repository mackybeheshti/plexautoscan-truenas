#!/usr/bin/env python3
import requests
import json
import sys

print("PlexAutoScan Connection Test")
print("=" * 40)

# Load config
try:
    with open('app/config/default_config.json', 'r') as f:
        config = json.load(f)
except FileNotFoundError:
    print("Error: Config file not found")
    sys.exit(1)

# Test Plex
print("\nTesting Plex connection...")
try:
    headers = {'X-Plex-Token': config.get('plex_token', '')}
    response = requests.get(f"{config['plex_url']}/identity", headers=headers, timeout=5)
    if response.status_code == 200:
        print(f"✓ Plex: Connected to {config['plex_url']}")
    else:
        print(f"✗ Plex: HTTP {response.status_code}")
except Exception as e:
    print(f"✗ Plex: {str(e)}")

# Test Ollama
print("\nTesting Ollama connection...")
try:
    response = requests.get(f"{config['ollama_url']}/api/tags", timeout=5)
    if response.status_code == 200:
        print(f"✓ Ollama: Connected to {config['ollama_url']}")
    else:
        print(f"✗ Ollama: HTTP {response.status_code}")
except Exception as e:
    print(f"✗ Ollama: {str(e)}")

print("\n" + "=" * 40)
print("Test complete!")
