#!/bin/bash

echo "Starting PlexAutoScan Services..."

# Start the background service
echo "Starting background service..."
python3 app/plexautoscan_service.py --service &
SERVICE_PID=$!

# Start the web interface
echo "Starting web interface..."
python3 app/webapp.py &
WEB_PID=$!

echo "Services started!"
echo "Background service PID: $SERVICE_PID"
echo "Web interface PID: $WEB_PID"
echo ""
echo "Web interface available at: http://localhost:8585"
echo "To stop: kill $SERVICE_PID $WEB_PID"

# Wait for both processes
wait
