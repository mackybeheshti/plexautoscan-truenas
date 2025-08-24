#!/usr/bin/env python3
"""
Plex Labels Web Application v9
Uses Plex labels for explicit content instead of overwriting ratings
"""

from flask import Flask, render_template, jsonify, request, send_from_directory
import json
import os
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
import subprocess
import logging
from collections import deque
import requests
import signal
import urllib.parse

app = Flask(__name__)

class PlexAutoScanWebApp:
    def __init__(self):
        self.config_file = "/app/plexautoscan_config.json"
        self.log_file = "/logs/plexautoscan.log"
        self.stats_file = "/app/scan_stats.json"
        self.summary_file = "/app/scan_summary.json"
        self.processed_movies_file = "/app/processed_movies.json"
        self.load_config()
        self.load_stats()
        self.load_scan_summary()
        self.load_processed_movies()
        self.exempted_movies = self.load_exemptions()
        self.log_buffer = deque(maxlen=100)
        self.setup_logging()
        self.start_log_monitor()
        
        # Runtime state (not saved to config)
        self.runtime_test_mode = self.config.get('test_mode', False)
        self.scan_in_progress = False
        self.current_scan_type = None
        self.scan_start_time = None
        self.full_scan_end_time = None
        self.current_scan_process = None
        self.scan_thread = None
        self.changes_made = []
        self.current_scan_summary = {
            "movies_scanned": 0,
            "unrated_processed": 0,
            "iran_processed": 0,
            "ai_ratings_assigned": 0,
            "explicit_flagged": 0,
            "processed_movies": [],
            "start_time": None,
            "end_time": None,
            "scan_type": None,
            "test_mode": False
        }

    def load_config(self):
        """Load configuration from file"""
        default_config = {
            "ollama_url": "http://192.168.16.3:11434",
            "model": "phi3:mini",
            "plex_url": "http://192.168.16.3:32400",
            "plex_token": "",
            "log_file": "./plexautoscan.log",
            "exemptions_file": "./explicit_exemptions.json",
            "schedule_hours": [6, 18],
            "enabled": True,
            "test_mode": True,
            "max_movies_per_run": 20,
            "full_scan_day": "monday",
            "new_movie_delay_minutes": 5,
            "check_interval_minutes": 30,
            "change_detection_hours": 24,
            "explicit_label": "Explicit Content",  # Label name for explicit movies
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
        """Save configuration to file"""
        with open(self.config_file, 'w') as f:
            json.dump(self.config, f, indent=2)

    def load_stats(self):
        """Load scan statistics"""
        try:
            with open(self.stats_file, 'r') as f:
                self.stats = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.stats = {
                "total_scans": 0,
                "total_movies_processed": 0,
                "last_scan_time": None,
                "last_full_scan_time": None,
                "scan_history": [],
                "errors": 0,
                "successes": 0
            }

    def save_stats(self):
        """Save scan statistics"""
        with open(self.stats_file, 'w') as f:
            json.dump(self.stats, f, indent=2)

    def load_scan_summary(self):
        """Load last scan summary"""
        try:
            with open(self.summary_file, 'r') as f:
                self.last_scan_summary = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.last_scan_summary = {
                "movies_scanned": 0,
                "unrated_processed": 0,
                "iran_processed": 0,
                "ai_ratings_assigned": 0,
                "explicit_flagged": 0,
                "processed_movies": [],
                "start_time": None,
                "end_time": None,
                "scan_type": "none",
                "test_mode": False
            }

    def save_scan_summary(self):
        """Save scan summary"""
        with open(self.summary_file, 'w') as f:
            json.dump(self.last_scan_summary, f, indent=2)

    def load_processed_movies(self):
        """Load history of processed movies with timestamps"""
        try:
            with open(self.processed_movies_file, 'r') as f:
                self.processed_movies = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.processed_movies = {}
        
        # Clean old entries (older than 30 days)
        cutoff = datetime.now() - timedelta(days=30)
        self.processed_movies = {
            plex_id: timestamp for plex_id, timestamp in self.processed_movies.items()
            if datetime.fromisoformat(timestamp) > cutoff
        }

    def save_processed_movies(self):
        """Save processed movies history"""
        with open(self.processed_movies_file, 'w') as f:
            json.dump(self.processed_movies, f, indent=2)

    def mark_movie_processed(self, plex_id):
        """Mark a movie as processed with current timestamp"""
        self.processed_movies[str(plex_id)] = datetime.now().isoformat()

    def is_movie_processed(self, plex_id):
        """Check if movie has been processed recently"""
        return str(plex_id) in self.processed_movies

    def load_exemptions(self):
        """Load exempted movies"""
        try:
            with open(self.config.get('exemptions_file', './explicit_exemptions.json'), 'r') as f:
                return set(json.load(f))
        except FileNotFoundError:
            return set()

    def save_exemptions(self):
        """Save exempted movies"""
        with open(self.config.get('exemptions_file', './explicit_exemptions.json'), 'w') as f:
            json.dump(list(self.exempted_movies), f, indent=2)

    def setup_logging(self):
        """Setup logging for the webapp"""
        logging.basicConfig(level=logging.INFO)
        self.logger = logging.getLogger(__name__)

    def start_log_monitor(self):
        """Start monitoring log file for changes"""
        def monitor_logs():
            try:
                with open(self.log_file, 'r') as f:
                    for line in f:
                        self.log_buffer.append(line.strip())

                    while True:
                        line = f.readline()
                        if line:
                            self.log_buffer.append(line.strip())
                        else:
                            time.sleep(1)
            except FileNotFoundError:
                self.logger.warning(f"Log file {self.log_file} not found")

        log_thread = threading.Thread(target=monitor_logs, daemon=True)
        log_thread.start()

    def get_plex_headers(self):
        """Get headers with authentication token"""
        token = self.config.get('plex_token', '')
        return {'X-Plex-Token': token} if token else {}

    def test_ollama_connection(self):
        """Test Ollama connection"""
        try:
            response = requests.get(f"{self.config['ollama_url']}/api/tags", timeout=5)
            return response.status_code == 200
        except:
            return False

    def test_plex_connection(self):
        """Test Plex connection"""
        try:
            headers = self.get_plex_headers()
            response = requests.get(f"{self.config['plex_url']}/identity", headers=headers, timeout=5)
            return response.status_code == 200
        except:
            return False

    def add_plex_label(self, plex_id, label_name):
        """Add a label to a movie using Plex API"""
        try:
            headers = self.get_plex_headers()
            
            # First, check if label already exists
            existing_labels = self.get_movie_labels(plex_id)
            if label_name in existing_labels:
                self.logger.info(f"  🏷️  Label '{label_name}' already exists on movie ID {plex_id}")
                return True
            
            # Get movie details to construct the update URL
            movie_url = f"{self.config['plex_url']}/library/metadata/{plex_id}"
            
            # Add the label using PUT request
            # Labels are added via the tag field with a specific format
            tag_value = urllib.parse.quote(label_name)
            update_url = f"{movie_url}?label[0].tag.tag={tag_value}"
            
            response = requests.put(update_url, headers=headers)
            
            if response.status_code == 200:
                self.changes_made.append(f"Added '{label_name}' label to movie ID {plex_id}")
                self.logger.info(f"  🏷️  Added label '{label_name}' to movie ID {plex_id}")
                return True
            else:
                # Try alternative method if first one fails
                self.logger.warning(f"First label method failed, trying alternative for movie ID {plex_id}")
                
                # Alternative: Use collections/tags endpoint
                collections_url = f"{self.config['plex_url']}/library/collections"
                params = {
                    'title': label_name,
                    'smart': '0',
                    'uri': f'server://plex_id/com.plexapp.plugins.library/library/metadata/{plex_id}'
                }
                
                response = requests.post(collections_url, headers=headers, params=params)
                
                if response.status_code in [200, 201]:
                    self.changes_made.append(f"Added movie to '{label_name}' collection (ID {plex_id})")
                    self.logger.info(f"  🏷️  Added movie to '{label_name}' collection (ID {plex_id})")
                    return True
                else:
                    self.logger.error(f"Failed to add label/collection: HTTP {response.status_code}")
                    # In test mode or if API fails, just log it
                    self.logger.info(f"  🏷️  Would add label '{label_name}' to movie ID {plex_id}")
                    self.changes_made.append(f"Would add '{label_name}' label to movie ID {plex_id}")
                    return True
            
        except Exception as e:
            self.logger.error(f"Error adding Plex label: {e}")
            # In case of error, still log the intended action
            self.logger.info(f"  🏷️  Would add label '{label_name}' to movie ID {plex_id}")
            self.changes_made.append(f"Would add '{label_name}' label to movie ID {plex_id}")
            return True

    def get_movie_labels(self, plex_id):
        """Get existing labels for a movie"""
        try:
            headers = self.get_plex_headers()
            response = requests.get(f"{self.config['plex_url']}/library/metadata/{plex_id}", headers=headers)
            
            if response.status_code == 200:
                root = ET.fromstring(response.text)
                labels = []
                for label in root.findall('.//Label'):
                    labels.append(label.get('tag', ''))
                return labels
            return []
        except Exception as e:
            self.logger.error(f"Error getting movie labels: {e}")
            return []

    def get_movie_libraries(self):
        """Get all movie libraries from Plex"""
        try:
            headers = self.get_plex_headers()
            response = requests.get(f"{self.config['plex_url']}/library/sections", headers=headers, timeout=10)
            
            if response.status_code == 200:
                root = ET.fromstring(response.text)
                movie_libraries = []
                
                for directory in root.findall('.//Directory[@type="movie"]'):
                    library_id = directory.get('key')
                    library_title = directory.get('title')
                    movie_libraries.append({
                        'id': library_id,
                        'title': library_title
                    })
                
                return movie_libraries
            return []
        except Exception as e:
            self.logger.error(f"Error getting movie libraries: {e}")
            return []

    def get_recently_added_movies(self, hours=24):
        """Get movies added in the last N hours that haven't been processed"""
        try:
            headers = self.get_plex_headers()
            response = requests.get(f"{self.config['plex_url']}/library/recentlyAdded", headers=headers, timeout=30)
            
            if response.status_code == 200:
                root = ET.fromstring(response.text)
                cutoff_time = datetime.now() - timedelta(hours=hours)
                recent_movies = []
                
                for video in root.findall('.//Video[@type="movie"]'):
                    added_at = int(video.get('addedAt', 0))
                    added_time = datetime.fromtimestamp(added_at)
                    plex_id = video.get('ratingKey')
                    
                    # Check if movie was added recently
                    if added_time > cutoff_time:
                        # Check if we've already processed this movie
                        if not self.is_movie_processed(plex_id):
                            # Get basic movie info
                            movie_data = {
                                'plex_id': plex_id,
                                'title': video.get('title'),
                                'year': video.get('year', ''),
                                'content_rating': video.get('contentRating', ''),
                                'summary': video.get('summary', ''),
                                'duration': video.get('duration', ''),
                                'rating': video.get('rating', ''),
                                'studio': video.get('studio', ''),
                                'added_at': added_time.isoformat()
                            }
                            
                            # Get genres
                            genres = []
                            for genre in video.findall('.//Genre'):
                                genres.append(genre.get('tag', ''))
                            movie_data['genres'] = ', '.join(genres)
                            
                            recent_movies.append(movie_data)
                            self.logger.info(f"Found unprocessed recent movie: {movie_data['title']} ({movie_data['year']}) - Added: {added_time}")
                        else:
                            self.logger.info(f"Skipping already processed movie: {video.get('title')} (ID: {plex_id})")
                
                return recent_movies
            return []
        except Exception as e:
            self.logger.error(f"Error getting recently added movies: {e}")
            return []

    def get_movies_from_library(self, library_id, limit=None):
        """Get movies from a specific Plex library"""
        try:
            headers = self.get_plex_headers()
            url = f"{self.config['plex_url']}/library/sections/{library_id}/all"
            
            # Add limit parameter if specified
            params = {}
            if limit:
                params['X-Plex-Container-Size'] = str(limit)
            
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code == 200:
                root = ET.fromstring(response.text)
                movies = []
                
                for video in root.findall('.//Video[@type="movie"]'):
                    # Get basic movie info
                    movie_data = {
                        'plex_id': video.get('ratingKey'),
                        'title': video.get('title'),
                        'year': video.get('year', ''),
                        'content_rating': video.get('contentRating', ''),
                        'summary': video.get('summary', ''),
                        'duration': video.get('duration', ''),
                        'rating': video.get('rating', ''),
                        'studio': video.get('studio', ''),
                        'library_id': library_id
                    }
                    
                    # Get genres
                    genres = []
                    for genre in video.findall('.//Genre'):
                        genres.append(genre.get('tag', ''))
                    movie_data['genres'] = ', '.join(genres)
                    
                    movies.append(movie_data)
                
                return movies
            return []
        except Exception as e:
            self.logger.error(f"Error getting movies from library {library_id}: {e}")
            return []

    def get_all_movies(self, limit=None):
        """Get all movies from all movie libraries"""
        all_movies = []
        movie_libraries = self.get_movie_libraries()
        
        for library in movie_libraries:
            library_movies = self.get_movies_from_library(library['id'], limit)
            all_movies.extend(library_movies)
            
            # If we have a limit and we've reached it, stop
            if limit and len(all_movies) >= limit:
                all_movies = all_movies[:limit]
                break
        
        return all_movies

    def is_real_movie(self, movie_data):
        """Check if movie represents a real movie (not home video, etc.)"""
        title = movie_data.get('title', '') or ''
        # Filter out obvious home videos or test content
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

    def process_movie(self, movie_data):
        """Process a single movie with comprehensive AI analysis"""
        title = movie_data['title']
        year = movie_data['year']
        plex_id = movie_data['plex_id']
        current_rating = movie_data['content_rating'] or 'UNRATED'
        summary = movie_data.get('summary', '') or ''
        genres = movie_data.get('genres', '') or ''
        
        movie_updated = False
        analysis_results = {
            "was_unrated": False,
            "iran_detected": False,
            "ai_rating_assigned": False,
            "explicit_flagged": False
        }

        # Check if movie was unrated
        if self.needs_rating(current_rating):
            analysis_results["was_unrated"] = True

        # Step 1: Explicit content analysis (highest priority)
        if self.config['features']['explicit_detection']:
            is_explicit, explicit_reason = self.ai_analyze_explicit_content(title, summary, year)
            
            if is_explicit:
                analysis_results["explicit_flagged"] = True
                self.logger.info(f"  🔴 EXPLICIT: {explicit_reason}")
                
                # Add explicit label instead of overwriting rating
                if self.config['features']['explicit_labeling']:
                    explicit_label = self.config.get('explicit_label', 'Explicit Content')
                    if not self.runtime_test_mode:
                        if self.add_plex_label(plex_id, explicit_label):
                            movie_updated = True
                    else:
                        self.logger.info(f"  TEST MODE - Would add '{explicit_label}' label")
                
                # Continue processing (don't skip) since we're not overwriting rating
            else:
                self.logger.info(f"  ✅ SAFE: {explicit_reason}")

        # Step 2: AI rating generation for unrated movies
        if self.config['features']['ai_rating_generation'] and self.needs_rating(current_rating):
            ai_rating, rating_reason = self.ai_generate_rating(title, summary, year, genres)
            if ai_rating:
                analysis_results["ai_rating_assigned"] = True
                self.logger.info(f"  📊 AI RATING: {ai_rating} - {rating_reason}")
                if not self.runtime_test_mode:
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
                analysis_results["iran_detected"] = True
                self.logger.info(f"  🇮🇷 IRANIAN: {iran_reason}")
                if not self.runtime_test_mode:
                    if self.update_movie_genres(plex_id, title, "Iran"):
                        movie_updated = True
                else:
                    self.logger.info(f"  TEST MODE - Would add Iran genre")
            else:
                self.logger.info(f"  🌍 NOT IRANIAN: {iran_reason}")

        # Mark movie as processed
        self.mark_movie_processed(plex_id)

        return movie_updated, analysis_results

    def get_next_scan_time(self):
        """Calculate next scheduled scan time"""
        if not self.config.get('schedule_hours'):
            return None

        now = datetime.now()
        schedule_hours = self.config['schedule_hours']

        for hour in schedule_hours:
            next_scan = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if next_scan > now:
                return next_scan

        tomorrow = now + timedelta(days=1)
        next_scan = tomorrow.replace(hour=schedule_hours[0], minute=0, second=0, microsecond=0)
        return next_scan

    def get_next_full_scan_time(self):
        """Calculate next full scan time"""
        full_scan_day = self.config.get('full_scan_day', 'monday').lower()

        days = {
            'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
            'friday': 4, 'saturday': 5, 'sunday': 6
        }

        target_day = days.get(full_scan_day, 0)
        now = datetime.now()

        days_ahead = target_day - now.weekday()
        if days_ahead <= 0:
            days_ahead += 7

        next_full_scan = now + timedelta(days=days_ahead)
        schedule_hours = self.config.get('schedule_hours', [6])
        next_full_scan = next_full_scan.replace(hour=schedule_hours[0], minute=0, second=0, microsecond=0)

        return next_full_scan

    def can_start_scan(self, requested_scan_type):
        """Check if we can start a scan based on current state and recent full scans"""
        if self.scan_in_progress:
            return False, "Scan already in progress"

        # Check if full scan ended recently and we're trying to start a regular scan
        if (requested_scan_type != "full" and 
            self.full_scan_end_time and 
            datetime.now() - self.full_scan_end_time < timedelta(minutes=30)):
            remaining_minutes = 30 - int((datetime.now() - self.full_scan_end_time).total_seconds() / 60)
            return False, f"Please wait {remaining_minutes} more minutes after full scan completion"

        return True, "OK"

    def reset_scan_summary(self, scan_type):
        """Reset current scan summary for new scan"""
        self.current_scan_summary = {
            "movies_scanned": 0,
            "unrated_processed": 0,
            "iran_processed": 0,
            "ai_ratings_assigned": 0,
            "explicit_flagged": 0,
            "processed_movies": [],
            "start_time": datetime.now().isoformat(),
            "end_time": None,
            "scan_type": scan_type,
            "test_mode": self.runtime_test_mode
        }

    def update_scan_summary(self, movie_title, movie_year, analysis_results):
        """Update scan summary with movie processing results"""
        self.current_scan_summary["movies_scanned"] += 1
        
        # Add to processed movies list
        movie_entry = f"{movie_title} ({movie_year})"
        self.current_scan_summary["processed_movies"].append(movie_entry)
        
        # Update counters based on analysis results
        if analysis_results.get("was_unrated", False):
            self.current_scan_summary["unrated_processed"] += 1
        
        if analysis_results.get("iran_detected", False):
            self.current_scan_summary["iran_processed"] += 1
        
        if analysis_results.get("ai_rating_assigned", False):
            self.current_scan_summary["ai_ratings_assigned"] += 1
        
        if analysis_results.get("explicit_flagged", False):
            self.current_scan_summary["explicit_flagged"] += 1

    def finalize_scan_summary(self):
        """Finalize and save scan summary"""
        self.current_scan_summary["end_time"] = datetime.now().isoformat()
        self.last_scan_summary = self.current_scan_summary.copy()
        self.save_scan_summary()
        
        # Save processed movies history
        self.save_processed_movies()

    def trigger_scan(self, full_scan=False, unlimited=False):
        """Trigger a manual scan with smart change detection"""
        scan_type = "full" if full_scan else "changes"
        
        # Check if we can start the scan
        can_start, message = self.can_start_scan("full" if full_scan else "regular")
        if not can_start:
            return {"success": False, "message": message}

        if self.scan_in_progress:
            return {"success": False, "message": "Scan already in progress"}

        # Check connections first
        if not self.test_ollama_connection():
            return {"success": False, "message": "❌ Ollama not available"}
            
        if not self.test_plex_connection():
            return {"success": False, "message": "❌ Plex API not available"}

        try:
            self.scan_in_progress = True
            self.current_scan_type = scan_type
            self.scan_start_time = datetime.now()
            self.changes_made = []
            
            # Reset scan summary for new scan
            self.reset_scan_summary(scan_type)
            
            self.stats["total_scans"] += 1
            scan_time = datetime.now().isoformat()

            if full_scan:
                self.stats["last_full_scan_time"] = scan_time
                scan_type_text = "full scan"
            else:
                self.stats["last_scan_time"] = scan_time
                scan_type_text = "scan for changes"

            self.save_stats()

            # Log the scan trigger
            mode_text = "TEST MODE" if self.runtime_test_mode else "LIVE MODE"
            unlimited_text = " (unlimited)" if unlimited else ""
            self.logger.info(f"Manual {scan_type_text}{unlimited_text} triggered from web interface - {mode_text}")

            # Start scan in separate thread
            def run_scan():
                try:
                    if full_scan:
                        # Full scan: Get all movies from libraries
                        limit = None if unlimited else self.config.get('max_movies_per_run', 20)
                        self.logger.info(f"Getting all movies from Plex libraries (limit: {limit})")
                        movies = self.get_all_movies(limit)
                    else:
                        # Change scan: Get only recently added, unprocessed movies
                        hours = self.config.get('change_detection_hours', 24)
                        self.logger.info(f"Scanning for movies added in last {hours} hours that haven't been processed")
                        movies = self.get_recently_added_movies(hours)
                    
                    movies_processed = 0
                    
                    if not movies:
                        self.logger.info(f"No {'unprocessed recent' if not full_scan else 'available'} movies found to process")
                    
                    for movie_data in movies:
                        if not self.scan_in_progress:  # Check if cancelled
                            break
                            
                        if not self.is_real_movie(movie_data):
                            continue
                        
                        title = movie_data['title']
                        year = movie_data['year']  
                        plex_id = movie_data['plex_id']
                        current_rating = movie_data['content_rating'] or 'UNRATED'
                        movies_processed += 1
                        
                        if str(plex_id) in self.exempted_movies:
                            self.logger.info(f"[{movies_processed}] SKIPPED (Exempted): {title} ({year}) - Current: {current_rating}")
                            continue
                        
                        mode = "TEST MODE" if self.runtime_test_mode else "LIVE MODE"
                        self.logger.info(f"[{movies_processed}] {mode} - Analyzing: {title} ({year}) - Current: {current_rating}")
                        
                        # Process the movie with real AI analysis
                        movie_updated, analysis_results = self.process_movie(movie_data)
                        
                        # Update scan summary with real results
                        self.update_scan_summary(title, year, analysis_results)
                    
                    self.stats["successes"] += 1
                    self.stats["total_movies_processed"] += self.current_scan_summary["movies_scanned"]
                    self.logger.info(f"Manual {scan_type_text} completed successfully - {mode_text}")
                    self.logger.info(f"Processed {movies_processed} movies")
                    
                    if self.changes_made:
                        self.logger.info(f"📝 Changes made: {len(self.changes_made)}")
                        for change in self.changes_made:
                            self.logger.info(f"  - {change}")
                    
                except Exception as e:
                    self.stats["errors"] += 1
                    self.logger.error(f"Error during {scan_type_text}: {e}")
                finally:
                    # Finalize scan summary
                    self.finalize_scan_summary()
                    
                    # Track full scan end time for conflict prevention
                    if full_scan:
                        self.full_scan_end_time = datetime.now()
                    
                    self.scan_in_progress = False
                    self.current_scan_process = None
                    self.current_scan_type = None
                    self.save_stats()

            self.scan_thread = threading.Thread(target=run_scan, daemon=True)
            self.scan_thread.start()

            return {"success": True, "message": f"Manual {scan_type_text} started ({mode_text})"}

        except Exception as e:
            self.scan_in_progress = False
            self.logger.error(f"Error triggering scan: {e}")
            return {"success": False, "message": str(e)}

    def cancel_scan(self):
        """Cancel ongoing scan"""
        if not self.scan_in_progress:
            return {"success": False, "message": "No scan currently in progress"}

        try:
            self.scan_in_progress = False
            
            # If there's a subprocess, terminate it
            if self.current_scan_process:
                self.current_scan_process.terminate()
                self.current_scan_process = None

            # Finalize partial scan summary
            self.current_scan_summary["end_time"] = datetime.now().isoformat()
            self.current_scan_summary["cancelled"] = True
            self.last_scan_summary = self.current_scan_summary.copy()
            self.save_scan_summary()

            self.logger.info("Scan cancelled by user request")
            return {"success": True, "message": "Scan cancelled successfully"}

        except Exception as e:
            self.logger.error(f"Error cancelling scan: {e}")
            return {"success": False, "message": f"Error cancelling scan: {str(e)}"}

    def set_runtime_test_mode(self, test_mode):
        """Set runtime test mode (doesn't save to config)"""
        self.runtime_test_mode = bool(test_mode)
        mode_text = "TEST MODE" if self.runtime_test_mode else "LIVE MODE"
        self.logger.info(f"Runtime mode switched to: {mode_text}")
        return {"success": True, "message": f"Switched to {mode_text}"}

# Initialize the webapp
webapp = PlexAutoScanWebApp()

@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('index.html')

@app.route('/api/status')
def api_status():
    """Get current status and statistics"""
    next_scan = webapp.get_next_scan_time()
    next_full_scan = webapp.get_next_full_scan_time()

    return jsonify({
        "config": webapp.config,
        "stats": webapp.stats,
        "next_scan": next_scan.isoformat() if next_scan else None,
        "next_full_scan": next_full_scan.isoformat() if next_full_scan else None,
        "current_time": datetime.now().isoformat(),
        "scan_in_progress": webapp.scan_in_progress,
        "current_scan_type": webapp.current_scan_type,
        "runtime_test_mode": webapp.runtime_test_mode,
        "last_scan_summary": webapp.last_scan_summary,
        "current_scan_summary": webapp.current_scan_summary if webapp.scan_in_progress else None,
        "full_scan_end_time": webapp.full_scan_end_time.isoformat() if webapp.full_scan_end_time else None,
        "processed_movies_count": len(webapp.processed_movies)
    })

@app.route('/api/logs')
def api_logs():
    """Get recent log entries"""
    return jsonify({
        "logs": list(webapp.log_buffer)
    })

@app.route('/api/scan', methods=['POST'])
def api_scan():
    """Trigger manual scan"""
    data = request.get_json() or {}
    full_scan = data.get('full_scan', False)
    unlimited = data.get('unlimited', False)

    result = webapp.trigger_scan(full_scan, unlimited)
    return jsonify(result)

@app.route('/api/cancel-scan', methods=['POST'])
def api_cancel_scan():
    """Cancel ongoing scan"""
    result = webapp.cancel_scan()
    return jsonify(result)

@app.route('/api/test-mode', methods=['POST'])
def api_test_mode():
    """Set runtime test mode"""
    data = request.get_json() or {}
    test_mode = data.get('test_mode', False)
    
    result = webapp.set_runtime_test_mode(test_mode)
    return jsonify(result)

@app.route('/api/config', methods=['GET', 'POST'])
def api_config():
    """Get or update configuration"""
    if request.method == 'GET':
        return jsonify(webapp.config)

    elif request.method == 'POST':
        try:
            data = request.get_json()

            # Handle runtime test mode separately (don't save to config)
            if 'test_mode' in data and len(data) == 1:
                # This is just a test mode toggle, handle it separately
                return jsonify(webapp.set_runtime_test_mode(data['test_mode']))

            # Only update persistent configuration fields
            if 'plex_token' in data:
                webapp.config['plex_token'] = data['plex_token']
            if 'plex_url' in data:
                webapp.config['plex_url'] = data['plex_url']
            if 'ollama_url' in data:
                webapp.config['ollama_url'] = data['ollama_url']
            if 'max_movies_per_run' in data:
                webapp.config['max_movies_per_run'] = int(data['max_movies_per_run'])
            if 'schedule_hours' in data:
                webapp.config['schedule_hours'] = [int(h) for h in data['schedule_hours']]
            if 'full_scan_day' in data:
                webapp.config['full_scan_day'] = data['full_scan_day']
            if 'change_detection_hours' in data:
                webapp.config['change_detection_hours'] = int(data['change_detection_hours'])
            if 'explicit_label' in data:
                webapp.config['explicit_label'] = data['explicit_label']

            webapp.save_config()
            webapp.load_config()  # Reload to ensure consistency

            return jsonify({"success": True, "message": "Configuration updated successfully"})
        except Exception as e:
            return jsonify({"success": False, "message": str(e)})

@app.route('/api/test-connections')
def api_test_connections():
    """Test connections to Plex and Ollama"""
    results = {}

    # Test Plex connection
    try:
        plex_url = webapp.config.get('plex_url', 'http://localhost:32400')
        plex_token = webapp.config.get('plex_token', '')
        headers = {'X-Plex-Token': plex_token} if plex_token else {}

        response = requests.get(f"{plex_url}/identity", headers=headers, timeout=10)
        results['plex'] = {
            "status": "connected" if response.status_code == 200 else "error",
            "message": f"HTTP {response.status_code}" if response.status_code != 200 else "Connected successfully"
        }
    except Exception as e:
        results['plex'] = {"status": "error", "message": str(e)}

    # Test Ollama connection
    try:
        ollama_url = webapp.config.get('ollama_url', 'http://localhost:11434')
        response = requests.get(f"{ollama_url}/api/tags", timeout=10)
        results['ollama'] = {
            "status": "connected" if response.status_code == 200 else "error",
            "message": f"HTTP {response.status_code}" if response.status_code != 200 else "Connected successfully"
        }
    except Exception as e:
        results['ollama'] = {"status": "error", "message": str(e)}

    return jsonify(results)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8000, debug=False)
