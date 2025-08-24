FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy application files
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ .

# Create directories for logs and config
RUN mkdir -p /logs /config

# Expose web interface port
EXPOSE 8585

# Run the web app by default
CMD ["python", "webapp.py"]
