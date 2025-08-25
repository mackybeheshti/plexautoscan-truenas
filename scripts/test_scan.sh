#!/bin/bash

echo "PlexAutoScan Test Run"
echo "====================="
echo ""
echo "This will run a single scan in TEST MODE (no changes will be made)"
echo ""

cd /mnt/nvme-pool-2T/macky-work/07-plexautoscan-truenas

# Run a single scan in test mode
python3 app/plexautoscan_service.py --run-once

echo ""
echo "Test scan complete!"
