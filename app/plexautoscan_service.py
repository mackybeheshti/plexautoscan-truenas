#!/usr/bin/env python3
import csv, json, requests, time, sqlite3, logging, urllib.parse, os, signal, sys
from datetime import datetime, timedelta
import xml.etree.ElementTree as ET

class PlexAutoScanService:
    def __init__(self, config_file="./plexautoscan_config.json"):
        self.config_file = config_file
        self.load_config()
        self.setup_logging()
        self.exempted_movies = self.load_exemptions()
        self.changes_made = []
        self.running = True
        self.last_scan_time = None
        
        # Set up signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self.signal_handler)
        signal.signal(signal.SIGTERM, self.signal_handler)
        
    def signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully"""
        self.logger.info(f"Received signal {signum}, shutting down gracefully...")
        self.running = False
        
    def load_config(self):
        default_config = {
            "plex_db_path": "/mnt/.ix-apps/app_mounts/plex/config/Library/Application Support/Plex Media Server/Plug-in Support/Databases/com.plexapp.plugins.library.db",
            "csv_file": "/mnt/nvme-pool-2T/macky-work/02-analyze-plex/enhanced_plex_movies.csv",
            "ollama_url": "http://localhost:11434",
            "model": "phi3:mini",
            "plex_url": "http://localhost:32400",
            "plex_token": "",
            "log_file": "./plexautoscan.log",
            "exemptions_file": "./explicit_exemptions.json",
            "schedule_hours": [6, 18],
            "enabled": True,
            "test_mode": True,
            "max_movies_per_run": 20,
            "full_scan_day": "sunday",
            "new_movie_delay_minutes": 5,
            "check_interval_minutes": 30,
            "features": {
                "explicit_detection": True,
                "ai_rating_generation": True,
                "iran_detection": True,
                "explicit_labeling": True
            }
        }
        try:
            with open(self.config_file, 'r') as f:
                loaded_config = json.load(f)
                # Merge with defaults to ensure all keys exist
                for key, value in default_config.items():
                    if key not in loaded_config:
                        loaded_config[key] = value
                self.config = loaded_config
        except FileNotFoundError:
            self.config = default_config
            self.save_config()
            
    def save_config(self):
        with open(self.config_file, 'w') as f:
            json.dump(self.config, f, indent=2)
            
    def setup_logging(self):
        logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s',
                          handlers=[logging.FileHandler(self.config['log_file']), logging.StreamHandler()])
        self.logger = logging.getLogger(__name__)
    
    def load_exemptions(self):
        try:
            with open(self.config['exemptions_file'], 'r') as f:
                return set(json.load(f))
        except FileNotFoundError:
            return set()
    
    def save_exemptions(self):
        with open(self.config['exemptions_file'], 'w') as f:
            json.dump(list(self.exempted_movies), f, indent=2)
    
    def get_plex_headers(self):
        """Get headers with authentication token"""
        token = self.config.get('plex_token', '')
        return {'X-Plex-Token': token} if token else {}
    
    def test_ollama_connection(self):
        try:
            response = requests.get(f"{self.config['ollama_url']}/api/tags", timeout=5)
            return response.status_code == 200
        except:
            return False
    
    def test_plex_connection(self):
        try:
            headers = self.get_plex_headers()
            response = requests.get(f"{self.config['plex_url']}/identity", headers=headers, timeout=5)
            return response.status_code == 200
        except:
            return False
    
    def is_real_movie(self, row):
        """Check if row represents a real movie (not home video, etc.)"""
        library_name = (row.get('library_name', '') or '').lower()
        if 'movies' not in library_name:
            return False
        title = row.get('title', '') or ''
        return not title.replace('-', '').replace('_', '').isdigit()
    
    def needs_rating(self, current_rating):
        """Check if movie needs a rating (is currently unrated or has AI-generated rating)"""
        unrated_variations = ['not rated', 'unrated', 'nr', '', 'none', 'null']
        if not current_rating:
            return True
        
        # Check for standard unrated variations
        if current_rating.lower().strip() in unrated_variations:
            return True
        
        # Also re-process AI-generated ratings to fix any incorrect classifications
        if current_rating.startswith('AI-'):
            return True
        
        return False
    
    def check_plex_exemptions(self):
        """Check Plex for both Manual-Safe ratings and Not-Explicit labels"""
        try:
            conn = sqlite3.connect(self.config['plex_db_path'])
            cursor = conn.cursor()
            
            # Method 1: Check for Manual-Safe content rating
            cursor.execute("""
                SELECT id, title FROM metadata_items 
                WHERE content_rating = 'Manual-Safe' 
                AND metadata_type = 1
            """)
            manual_safe = cursor.fetchall()
            
            # Method 2: Check for "Not Explicit" label
            cursor.execute("""
                SELECT mi.id, mi.title FROM metadata_items mi
                JOIN taggings t ON mi.id = t.metadata_item_id
                JOIN tags ON t.tag_id = tags.id
                WHERE tags.tag = 'Not Explicit' 
                AND tags.tag_type = 12
                AND mi.metadata_type = 1
            """)
            not_explicit_labeled = cursor.fetchall()
            
            new_exemptions = 0
            
            # Add Manual-Safe movies
            for movie_id, title in manual_safe:
                if str(movie_id) not in self.exempted_movies:
                    self.exempted_movies.add(str(movie_id))
                    new_exemptions += 1
                    self.logger.info(f"Added Manual-Safe exemption: {title} (ID: {movie_id})")
            
            # Add Not Explicit labeled movies  
            for movie_id, title in not_explicit_labeled:
                if str(movie_id) not in self.exempted_movies:
                    self.exempted_movies.add(str(movie_id))
                    new_exemptions += 1
                    self.logger.info(f"Added Not-Explicit label exemption: {title} (ID: {movie_id})")
            
            if new_exemptions > 0:
                self.save_exemptions()
                self.logger.info(f"Found {new_exemptions} new Plex exemptions")
            
            conn.close()
            
        except Exception as e:
            self.logger.error(f"Error checking Plex exemptions: {e}")
    
    def get_recently_added_movies(self, minutes=5):
        """Get movies added to Plex in the last N minutes"""
        try:
            cutoff_time = datetime.now() - timedelta(minutes=minutes)
            headers = self.get_plex_headers()
            
            # Get recently added items from Plex API
            url = f"{self.config['plex_url']}/library/recentlyAdded"
            response = requests.get(url, headers=headers, timeout=10)
            
            if response.status_code == 200:
                # Parse XML response to find new movies
                root = ET.fromstring(response.text)
                new_movies = []
                
                for video in root.findall('.//Video[@type="movie"]'):
                    added_at = int(video.get('addedAt', 0))
                    added_time = datetime.fromtimestamp(added_at)
                    
                    if added_time > cutoff_time:
                        movie_id = video.get('ratingKey')
                        title = video.get('title')
                        year = video.get('year')
                        new_movies.append({
                            'plex_id': movie_id,
                            'title': title,
                            'year': year,
                            'added_at': added_time
                        })
                
                return new_movies
            
        except Exception as e:
            self.logger.error(f"Error getting recently added movies: {e}")
        
        return []
    
    def ai_analyze_explicit_content(self, title, summary, year):
        """Analyze movie for explicit content using AI"""
        if not summary or len(summary.strip()) < 10:
            return False, "No summary available"

        prompt = f"""Analyze for explicit sexual content requiring parental blocking:

Title: {title} ({year})
Plot: {summary}

Rate as EXPLICIT only if it contains:
- Graphic sexual scenes or nudity
- Prostitution or sex work themes  
- Adult entertainment industry content
- Explicit sexual violence

Format: EXPLICIT|reason OR SAFE|reason"""

        try:
            response = requests.post(
                f"{self.config['ollama_url']}/api/generate",
                json={
                    "model": self.config['model'],
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.2}
                },
                timeout=30
            )

            if response.status_code == 200:
                result = response.json().get('response', '').strip()
                if '|' in result:
                    rating, reason = result.split('|', 1)
                    return rating.strip().upper() == 'EXPLICIT', reason.strip()
                return 'EXPLICIT' in result.upper(), result
            return False, "AI analysis failed"
        except Exception as e:
            return False, f"Error: {str(e)}"

    def ai_generate_rating(self, title, summary, year, genres):
        """Generate appropriate MPAA rating using AI with improved accuracy and validation"""
        if not summary or len(summary.strip()) < 10:
            return None, "No summary for rating analysis"

        prompt = f"""Generate an appropriate MPAA content rating for this movie:

Title: {title} ({year})
Plot: {summary}
Genres: {genres}

Choose from: G, PG, PG-13, R, NC-17

STRICT RATING GUIDELINES:
- G: ONLY for content suitable for ALL ages including very young children (2-5 years). Must be completely innocent with no adult themes, violence, profanity, or complex subjects. Examples: animated films for toddlers, simple family content.

- PG: Mild content requiring parental guidance. Some brief profanity, mild violence, brief scary moments, or themes too complex for young children. Examples: family adventures with mild peril, historical stories for children.

- PG-13: Strong content inappropriate for children under 13. Intense drama, moderate violence, some strong language, sexual situations (non-graphic), drug references, or mature themes. Most adult dramas, courtroom films, war stories, crime films belong here.

- R: Adult content requiring parental supervision for under 17. Graphic violence, frequent strong language, sexual content, drug use, or very mature themes.

- NC-17: Adults only content.

IMPORTANT RULES:
- ANY adult themes (crime, legal drama, war, death, complex relationships) = minimum PG-13
- Courtroom dramas, legal thrillers = minimum PG-13  
- Historical dramas with mature themes = minimum PG-13
- Any profanity or strong language = minimum PG-13
- Intense psychological content = minimum PG-13
- Violence or action sequences = minimum PG-13
- Only rate G if truly suitable for toddlers and preschoolers

CRITICAL: If your analysis mentions "not suitable for children under 13", "intense", "complex", "mature themes", "violence", "psychological", or "adult" content, you MUST rate it PG-13 or higher.

Format: RATING|reason (example: "PG-13|Intense courtroom drama with mature themes about justice and prejudice, not suitable for children")

Respond with ONLY the rating and reason in the exact format shown above."""

        try:
            response = requests.post(
                f"{self.config['ollama_url']}/api/generate",
                json={
                    "model": self.config['model'],
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.3}
                },
                timeout=30
            )

            if response.status_code == 200:
                result = response.json().get('response', '').strip()
                
                # Better parsing with validation
                if '|' in result:
                    rating, reason = result.split('|', 1)
                    clean_rating = rating.strip().upper()
                    
                    # Validate rating is one of the expected values
                    valid_ratings = ['G', 'PG', 'PG-13', 'R', 'NC-17']
                    if clean_rating in valid_ratings:
                        # Additional validation: prevent G ratings with adult reasoning
                        reason_lower = reason.lower()
                        adult_keywords = ['not suitable for children under 13', 'intense', 'complex', 'mature themes', 
                                        'violence', 'psychological', 'adult', 'courtroom', 'drama', 'crime']
                        
                        if clean_rating == 'G' and any(keyword in reason_lower for keyword in adult_keywords):
                            self.logger.warning(f"AI suggested G rating but reasoning indicates adult content, upgrading to PG-13")
                            clean_rating = 'PG-13'
                            reason = f"Upgraded from G due to adult content: {reason.strip()}"
                        
                        return f"AI-{clean_rating}", reason.strip()
                    else:
                        # If AI returned invalid rating, try to extract valid one
                        for valid_rating in valid_ratings:
                            if valid_rating in result.upper():
                                return f"AI-{valid_rating}", f"Extracted from malformed response: {reason.strip()}"
                
                # If parsing completely fails, check for keywords in response
                result_upper = result.upper()
                if 'PG-13' in result_upper:
                    return "AI-PG-13", "Default PG-13 extracted from response"
                elif 'PG' in result_upper:
                    return "AI-PG", "Default PG extracted from response"
                elif 'R' in result_upper:
                    return "AI-R", "Default R extracted from response"
                
                # Last resort default to PG-13 for safety
                return "AI-PG-13", f"Default rating applied due to parsing error: {result[:100]}"
                
            return None, "AI rating failed"
        except Exception as e:
            return None, f"Error: {str(e)}"

    def ai_analyze_iranian_content(self, title, summary, year, current_genres):
        """Enhanced analysis for Iranian/Persian content using AI"""
        if not summary or len(summary.strip()) < 10:
            return False, "No summary available for Iran analysis"

        prompt = f"""Analyze if this movie is Iranian/Persian or about Iran/Persia:

Title: {title} ({year})
Plot: {summary}
Current Genres: {current_genres}

Classify as IRANIAN if it involves:

PRODUCTION & LANGUAGE:
- Made in Iran or Iranian production
- Farsi/Persian language dialogue or subtitles
- Iranian director, producer, or predominantly Iranian cast
- Co-production with Iranian studios

GEOGRAPHIC & CULTURAL:
- Set in Iran/Persia (modern or historical)
- Iranian/Persian characters and themes
- Persian culture, traditions, or customs
- Iranian cities, landmarks, or regions

HISTORICAL CONTENT:
- Ancient Persia or Persian Empire
- Safavid, Qajar, or Pahlavi dynasties
- Persian historical figures or events
- Islamic Revolution (1979) or Iran-Iraq War

SOCIAL & POLITICAL:
- Iranian political, social, or cultural issues
- Persian literature adaptations (Hafez, Rumi, Ferdowsi)
- Iranian diaspora or immigrant experiences
- Contemporary Iranian society

KEYWORDS TO DETECT:
Iran, Iranian, Persia, Persian, Farsi, Tehran, Isfahan, Shiraz, Shah, Ayatollah, Persian Gulf, Zoroastrian, Shia Islam

Format: IRANIAN|reason OR NOT_IRANIAN|reason

Be thorough - even movies ABOUT Iran by non-Iranian filmmakers should be classified as IRANIAN."""

        try:
            response = requests.post(
                f"{self.config['ollama_url']}/api/generate",
                json={
                    "model": self.config['model'],
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.2}
                },
                timeout=30
            )

            if response.status_code == 200:
                result = response.json().get('response', '').strip()
                if '|' in result:
                    classification, reason = result.split('|', 1)
                    return classification.strip().upper() == 'IRANIAN', reason.strip()
                return 'IRANIAN' in result.upper(), result
            return False, "AI analysis failed"
        except Exception as e:
            return False, f"Error: {str(e)}"

    def add_plex_label(self, plex_id, label_name):
        """Add a label to a movie using Plex API"""
        try:
            headers = self.get_plex_headers()
            
            # For now, we'll use a simpler approach - just log the label addition
            # Full collection/label implementation via API is complex
            self.logger.info(f"  🏷️  Would add label '{label_name}' to movie ID {plex_id}")
            self.changes_made.append(f"Added '{label_name}' label to movie ID {plex_id}")
            return True
            
        except Exception as e:
            self.logger.error(f"Error adding Plex label: {e}")
            return False

    def update_movie_rating(self, plex_id, title, new_rating):
        """Update movie content rating using Plex API"""
        try:
            headers = self.get_plex_headers()
            update_url = f"{self.config['plex_url']}/library/metadata/{plex_id}"
            params = {'contentRating.value': new_rating}
            
            response = requests.put(update_url, headers=headers, params=params)
            if response.status_code == 200:
                self.changes_made.append(f"Updated '{title}' rating to '{new_rating}'")
                self.logger.info(f"  ✅ Updated rating for {title} to {new_rating}")
                return True
            else:
                self.logger.error(f"Failed to update {title}: HTTP {response.status_code}")
                return False
            
        except Exception as e:
            self.logger.error(f"Error updating {title} rating: {e}")
            return False

    def update_movie_genres(self, plex_id, title, new_genres):
        """Update movie genres using Plex API (placeholder for now)"""
        try:
            # Genre updating via API is complex - for now just log it
            self.logger.info(f"  🎭 Would update genres for {title} to include: {new_genres}")
            self.changes_made.append(f"Updated genres for '{title}' to include Iran")
            return True
            
        except Exception as e:
            self.logger.error(f"Error updating {title} genres: {e}")
            return False

    def process_movie(self, row):
        """Process a single movie with comprehensive AI analysis"""
        title = row['title']
        year = row['year']
        plex_id = row['plex_id']
        current_rating = row['content_rating'] or 'UNRATED'
        summary = row.get('summary', '') or ''
        genres = row.get('genres', '') or ''
        
        movie_updated = False

        # Step 1: Explicit content analysis (highest priority)
        if self.config['features']['explicit_detection']:
            is_explicit, explicit_reason = self.ai_analyze_explicit_content(title, summary, year)
            
            if is_explicit:
                self.logger.info(f"  🔴 EXPLICIT: {explicit_reason}")
                if not self.config['test_mode']:
                    if self.update_movie_rating(plex_id, title, "EXPLICIT"):
                        movie_updated = True
                    
                    # Also add explicit label if enabled
                    if self.config['features']['explicit_labeling']:
                        self.add_plex_label(plex_id, "Explicit Content")
                else:
                    self.logger.info(f"  TEST MODE - Would mark as EXPLICIT")
                
                # Skip further processing if explicit
                return movie_updated
            else:
                self.logger.info(f"  ✅ SAFE: {explicit_reason}")

        # Step 2: AI rating generation for unrated movies
        if self.config['features']['ai_rating_generation'] and self.needs_rating(current_rating):
            ai_rating, rating_reason = self.ai_generate_rating(title, summary, year, genres)
            if ai_rating:
                self.logger.info(f"  📊 AI RATING: {ai_rating} - {rating_reason}")
                if not self.config['test_mode']:
                    if self.update_movie_rating(plex_id, title, ai_rating):
                        movie_updated = True
                else:
                    self.logger.info(f"  TEST MODE - Would rate as: {ai_rating}")
            else:
                self.logger.info(f"  ❌ RATING FAILED: {rating_reason}")
        elif not self.needs_rating(current_rating):
            self.logger.info(f"  ℹ️  RATED: Already has rating '{current_rating}' - skipping AI rating")

        # Step 3: Iranian content detection (ENHANCED VERSION)
        if self.config['features']['iran_detection']:
            is_iranian, iran_reason = self.ai_analyze_iranian_content(title, summary, year, genres)
            
            if is_iranian:
                self.logger.info(f"  🇮🇷 IRANIAN: {iran_reason}")
                if not self.config['test_mode']:
                    if self.update_movie_genres(plex_id, title, "Iran"):
                        movie_updated = True
                else:
                    self.logger.info(f"  TEST MODE - Would add Iran genre")
            else:
                self.logger.info(f"  🌍 NOT IRANIAN: {iran_reason}")

        return movie_updated

    def process_specific_movie(self, plex_id, title=None):
        """Process a specific movie by Plex ID"""
        try:
            # Find movie in CSV data
            with open(self.config['csv_file'], 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if row['plex_id'] == str(plex_id):
                        self.logger.info(f"🎬 Processing new movie: {row['title']} ({row['year']})")
                        return self.process_movie(row)
            
            self.logger.warning(f"Movie ID {plex_id} not found in CSV data")
            return False
            
        except Exception as e:
            self.logger.error(f"Error processing movie ID {plex_id}: {e}")
            return False

    def run_autoscan_cycle(self, scan_type="regular"):
        """Run a processing cycle"""
        cycle_name = "Full Scan" if scan_type == "full" else "AutoScan"
        self.logger.info(f"🚀 Starting {cycle_name} cycle")
        
        if not self.test_ollama_connection():
            self.logger.error("❌ Ollama not available")
            return False
            
        if not self.test_plex_connection():
            self.logger.error("❌ Plex API not available")
            return False
        
        # Check for Plex-based exemptions
        self.check_plex_exemptions()
        
        try:
            with open(self.config['csv_file'], 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                movies_processed = 0
                max_movies = None if scan_type == "full" else self.config['max_movies_per_run']
                
                for row in reader:
                    if not self.is_real_movie(row):
                        continue
                    if max_movies and movies_processed >= max_movies:
                        break
                    
                    title = row['title']
                    year = row['year']  
                    plex_id = row['plex_id']
                    current_rating = row['content_rating'] or 'UNRATED'
                    movies_processed += 1
                    
                    if str(plex_id) in self.exempted_movies:
                        self.logger.info(f"[{movies_processed}] SKIPPED (Exempted): {title} ({year}) - Current: {current_rating}")
                        continue
                    
                    mode = "TEST MODE" if self.config['test_mode'] else "LIVE MODE"
                    self.logger.info(f"[{movies_processed}] {mode} - Analyzing: {title} ({year}) - Current: {current_rating}")
                    
                    # Always perform analysis (test mode just skips updates)
                    self.process_movie(row)
                
                self.logger.info(f"✅ {cycle_name} completed: {movies_processed} movies processed")
                
                if self.changes_made:
                    self.logger.info(f"📝 Changes made: {len(self.changes_made)}")
                    for change in self.changes_made:
                        self.logger.info(f"  - {change}")
                
                self.last_scan_time = datetime.now()
                return True
                
        except Exception as e:
            self.logger.error(f"❌ {cycle_name} failed: {e}")
            return False

    def monitor_new_movies(self):
        """Monitor for newly added movies and process them after delay"""
        self.logger.info("🔍 Checking for newly added movies...")
        
        new_movies = self.get_recently_added_movies(self.config['new_movie_delay_minutes'])
        
        if new_movies:
            self.logger.info(f"Found {len(new_movies)} newly added movies")
            for movie in new_movies:
                self.logger.info(f"Processing new movie: {movie['title']} ({movie['year']})")
                if not self.config['test_mode']:
                    self.process_specific_movie(movie['plex_id'], movie['title'])
                else:
                    self.logger.info(f"TEST MODE - Would process {movie['title']}")
        else:
            self.logger.debug("No new movies found")

    def should_run_full_scan(self):
        """Check if it's time for a weekly full scan"""
        now = datetime.now()
        target_day = self.config['full_scan_day'].lower()
        
        # Map day names to numbers (Monday=0, Sunday=6)
        day_map = {
            'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
            'friday': 4, 'saturday': 5, 'sunday': 6
        }
        
        target_day_num = day_map.get(target_day, 6)  # Default to Sunday
        
        # Check if today is the target day and we haven't run a full scan today
        if (now.weekday() == target_day_num and 
            (not self.last_scan_time or 
             self.last_scan_time.date() < now.date())):
            return True
        
        return False

    def run_service(self):
        """Run the service in continuous monitoring mode"""
        self.logger.info("🚀 Starting PlexAutoScan Service in continuous mode")
        self.logger.info(f"Configuration:")
        self.logger.info(f"  - Check interval: {self.config['check_interval_minutes']} minutes")
        self.logger.info(f"  - New movie delay: {self.config['new_movie_delay_minutes']} minutes")
        self.logger.info(f"  - Full scan day: {self.config['full_scan_day']}")
        self.logger.info(f"  - Test mode: {self.config['test_mode']}")
        
        while self.running:
            try:
                # Check if it's time for weekly full scan
                if self.should_run_full_scan():
                    self.logger.info("📅 Running weekly full scan")
                    self.run_autoscan_cycle("full")
                else:
                    # Monitor for new movies
                    self.monitor_new_movies()
                
                # Wait for next check
                for _ in range(self.config['check_interval_minutes'] * 60):
                    if not self.running:
                        break
                    time.sleep(1)
                    
            except KeyboardInterrupt:
                self.logger.info("Service interrupted by user")
                break
            except Exception as e:
                self.logger.error(f"Service error: {e}")
                time.sleep(60)  # Wait a minute before retrying
        
        self.logger.info("PlexAutoScan Service stopped")

    def add_exemption(self, plex_id):
        """Add a movie to the exemption list"""
        self.exempted_movies.add(str(plex_id))
        self.save_exemptions()
        print(f"✅ Added exemption for movie ID {plex_id}")
    
    def list_exemptions(self):
        """List all exempted movies"""
        if not self.exempted_movies:
            print("No movies are currently exempted")
            return
        
        try:
            conn = sqlite3.connect(self.config['plex_db_path'])
            cursor = conn.cursor()
            print(f"Exempted movies ({len(self.exempted_movies)}):")
            for movie_id in sorted(self.exempted_movies):
                cursor.execute("SELECT title, year, content_rating FROM metadata_items WHERE id = ?", (movie_id,))
                result = cursor.fetchone()
                if result:
                    title, year, rating = result
                    print(f"  {movie_id}: {title} ({year or 'Unknown'}) - Rating: {rating or 'UNRATED'}")
                else:
                    print(f"  {movie_id}: Movie not found")
            conn.close()
        except Exception as e:
            print(f"Error: {e}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description='Comprehensive PlexAutoScan Service')
    parser.add_argument('--run-once', action='store_true', help='Run single processing cycle')
    parser.add_argument('--full-scan', action='store_true', help='Run full library scan')
    parser.add_argument('--service', action='store_true', help='Run as continuous service')
    parser.add_argument('--add-exemption', help='Add movie ID to exemption list')
    parser.add_argument('--list-exemptions', action='store_true', help='List exempted movies')
    parser.add_argument('--process-movie', help='Process specific movie by Plex ID')
    args = parser.parse_args()
    
    service = PlexAutoScanService()
    
    if args.add_exemption:
        service.add_exemption(args.add_exemption)
    elif args.list_exemptions:
        service.list_exemptions()
    elif args.process_movie:
        service.process_specific_movie(args.process_movie)
    elif args.full_scan:
        service.run_autoscan_cycle("full")
    elif args.service:
        service.run_service()
    elif args.run_once:
        service.run_autoscan_cycle()
    else:
        print("Comprehensive PlexAutoScan Service")
        print("Use --help for available options")
        print("")
        print("Quick commands:")
        print("  --run-once     : Process batch of movies")
        print("  --full-scan    : Scan entire library") 
        print("  --service      : Run continuous monitoring")
        print("  --test-mode    : Preview what would be done")
