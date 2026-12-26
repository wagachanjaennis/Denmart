import os, re, json, hmac, secrets, sqlite3, shutil, time, threading, zipfile, csv, math, socket, ipaddress, urllib.request, urllib.error, xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, quote_plus, urljoin
from html.parser import HTMLParser
from html import unescape
from xml.sax.saxutils import escape as xml_escape
from flask import Flask, render_template, request, redirect, url_for, session, send_from_directory, send_file, abort, make_response, has_request_context, jsonify
from flask_session import Session
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
import bcrypt, qrcode
from io import BytesIO
from hashlib import sha256
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

BASE=Path(__file__).resolve().parent
APP_RELEASE='ks-2026-12-26-release-27-spu-directory-editor'
load_dotenv(BASE/'.env')
PROD=os.environ.get('RENDER')=='true' or bool(os.environ.get('RENDER_EXTERNAL_URL')) or os.environ.get('FLASK_ENV')=='production'
# Public launch tariff (KES). Keep this table as the single source of truth for
# the advertiser form, referral conversions, payment validation and admin views.
PROMOTION_PRICES = {
 'vip': {30: 3000, 60: 5500, 90: 7500},
 'vvip': {30: 6000, 60: 11000, 90: 15000},
}
PROMOTION_DURATIONS = (30, 60, 90)

# Global Opportunities is initially a supervised discovery and interest service.
# Pathways are opened or paused by the administrator using simple operating switches.
# Opportunity-source verification and applicant-facing review remain separate controls.
GLOBAL_DESTINATIONS = [
 {'name':'United Kingdom','slug':'united-kingdom','group':'English-speaking','hint':'Universities, colleges and scholarship routes.'},
 {'name':'United States','slug':'united-states','group':'English-speaking','hint':'Universities, colleges and funded programmes.'},
 {'name':'Canada','slug':'canada','group':'English-speaking','hint':'Study pathways, institutions and funding options.'},
 {'name':'Australia','slug':'australia','group':'English-speaking','hint':'International study and eligible scholarship options.'},
 {'name':'New Zealand','slug':'new-zealand','group':'English-speaking','hint':'Study programmes and institution information.'},
 {'name':'Ireland','slug':'ireland','group':'English-speaking','hint':'Higher education and scholarship opportunities.'},
 {'name':'South Africa','slug':'south-africa','group':'English-speaking','hint':'Universities and regional study opportunities.'},
 {'name':'Germany','slug':'germany','group':'Additional destinations','hint':'Check each programme’s language and entry requirements.'},
 {'name':'France','slug':'france','group':'Additional destinations','hint':'Check programme language and admission requirements.'},
 {'name':'Italy','slug':'italy','group':'Additional destinations','hint':'Review course language, costs and entry criteria.'},
 {'name':'Türkiye','slug':'turkiye','group':'Additional destinations','hint':'Compare programmes and the language of instruction.'},
 {'name':'Global / multiple destinations','slug':'global-multiple-destinations','group':'International opportunities','hint':'Opportunities available across more than one country. Check each listing for its eligible locations.'},
]
GLOBAL_DESTINATION_BY_SLUG = {item['slug']: item for item in GLOBAL_DESTINATIONS}
GLOBAL_PLANS = {
 'basic': {'label':'BASIC','price':600,'countries':1,'scope':'One selected country','credits':5},
 'vip': {'label':'VIP','price':1500,'countries':3,'scope':'Up to three selected countries','credits':5},
 'vvip': {'label':'VVIP','price':2500,'countries':len(GLOBAL_DESTINATIONS),'scope':'All listed destinations','credits':5},
}
GLOBAL_PARTNER_FEES = {
 'institution': {'label':'Universities, colleges & learning institutions','price':30000},
 'sponsor': {'label':'Scholarship sponsors & foundations','price':25000},
 'employer': {'label':'International employers','price':35000},
 'licensed_agency': {'label':'Licensed recruitment agencies','price':50000},
}
GLOBAL_PATHWAYS = {'study':'Study abroad','scholarship':'Scholarship seeker','employment':'Overseas work interest'}

PORTAL_PACKAGES = {
 'basic': {'label':'Essential Website','description':'A professional school website with core information pages.'},
 'standard': {'label':'School Portal','description':'A fuller website with content management and admissions tools.'},
 'advanced': {'label':'Advanced School Portal','description':'A tailored platform with expanded parent, student and operational features.'},
}
PORTAL_FEATURES = [
 ('admissions','Admissions and application forms'),
 ('gallery','Photo and video gallery'),
 ('staff','Staff and teacher directory'),
 ('news','News, notices and events manager'),
 ('downloads','Downloads and document centre'),
 ('parent_login','Parent login area'),
 ('student_login','Student login area'),
 ('results','Results and academic records'),
 ('fees','Fee statements and payment integration'),
 ('sms_whatsapp','SMS / WhatsApp notifications'),
 ('multi_campus','Multi-campus support'),
 ('content_migration','Migration of existing website content'),
]
PORTAL_STATUS = {
 'new':'Request received', 'awaiting_quote':'Quotation being prepared', 'requirements':'Requirements reviewed',
 'approved':'Project approved', 'awaiting_payment':'Awaiting initial deposit',
 'design':'Design and planning', 'development':'Development in progress', 'testing':'Client review and testing',
 'completed':'Completed and handed over', 'on_hold':'Temporarily on hold'
}
# Editable starter estimates, seeded only when a database has never had portal pricing.
# These are initial business estimates, not a payment-provider or signed-quote integration.
PORTAL_STARTER_PRICES = {
 'portal_base_basic':25000, 'portal_base_standard':55000, 'portal_base_advanced':95000,
 'portal_annual_hosting':9000,
 'portal_feature_admissions':6000, 'portal_feature_gallery':3500,
 'portal_feature_staff':3000, 'portal_feature_news':4000,
 'portal_feature_downloads':2500, 'portal_feature_parent_login':12000,
 'portal_feature_student_login':12000, 'portal_feature_results':15000,
 'portal_feature_fees':18000, 'portal_feature_sms_whatsapp':6000,
 'portal_feature_multi_campus':12000, 'portal_feature_content_migration':5000,
 'portal_deposit_percent':50,
}
PORTAL_PRICE_KEYS = {
 'basic':'portal_base_basic','standard':'portal_base_standard','advanced':'portal_base_advanced',
 **{key:'portal_feature_'+key for key,_label in PORTAL_FEATURES},
 'annual_hosting':'portal_annual_hosting'
}
def promotion_price(tier, duration_days):
 try: return PROMOTION_PRICES[tier][int(duration_days)]
 except (KeyError, TypeError, ValueError): return None

# Production must use durable storage. Never silently fall back to the code
# checkout for the database, uploads, backups or session key: that would make
# data appear to vanish on a later deploy/restart. Development may use ./storage.
def _writable_directory(path):
 try:
  path.mkdir(parents=True,exist_ok=True)
  probe=path/f'.schools-write-check-{os.getpid()}'
  fd=os.open(str(probe),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  os.close(fd)
  probe.unlink(missing_ok=True)
  return True
 except OSError:
  return False

configured_data=os.environ.get('DATA_DIR','').strip()
# Prefer the Render persistent disk, but do not prevent a code deployment from
# starting when an existing Render service has not attached that disk yet.
# The admin can restore the site's SQLite backup after the code is live.
_candidates=[]
if configured_data:
 _candidates.append(Path(configured_data).expanduser())
if PROD:
 _candidates.extend([Path('/var/data'), BASE/'storage', Path('/tmp/schools-data')])
else:
 _candidates.append(BASE/'storage')
DATA=None
for _candidate in _candidates:
 _candidate=_candidate.resolve()
 if _writable_directory(_candidate):
  DATA=_candidate
  if PROD and _candidate == Path('/var/data'):
   print('SCHOOLS storage: using Render persistent disk at /var/data.')
  elif PROD:
   print(f'WARNING: SCHOOLS persistent disk is not mounted; using temporary writable storage at {_candidate}. Restore the SQLite backup after attaching persistent storage.')
  break
if DATA is None:
 raise RuntimeError('SCHOOLS cannot find a writable data directory. Check DATA_DIR and Render disk permissions.')
UPLOAD=DATA/'uploads'; BACKUP=DATA/'backups'
for folder in (UPLOAD,BACKUP):
 folder.mkdir(parents=True,exist_ok=True)
PORT=int(os.environ.get('PORT','10000'))
# The custom domain is the public canonical origin. Override only when deploying a deliberate staging copy.
SITE=(os.environ.get('CANONICAL_SITE_URL') or ('https://kenyanschools.co.ke' if PROD else f'http://localhost:{PORT}')).rstrip('/')
ADMIN_USERNAME=os.environ.get('ADMIN_USERNAME','admin')
ADMIN_PASSWORD=os.environ.get('ADMIN_PASSWORD','')
if PROD and (not ADMIN_USERNAME or not ADMIN_PASSWORD):
 raise RuntimeError('Set ADMIN_USERNAME and ADMIN_PASSWORD in Render environment variables.')
ADMIN_PASSWORD_HASH=bcrypt.hashpw(ADMIN_PASSWORD.encode(),bcrypt.gensalt()) if ADMIN_PASSWORD else None

def load_persistent_session_key(path):
 key_path=path/'.schools-session-key'
 try:
  fd=os.open(str(key_path),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  key=secrets.token_bytes(64)
  with os.fdopen(fd,'wb') as handle:
   handle.write(key); handle.flush(); os.fsync(handle.fileno())
  return key
 except FileExistsError:
  key=key_path.read_bytes()
  if len(key)<32:
   raise RuntimeError('The stored session key is invalid. Keep the Render persistent disk attached and restore the key file.')
  return key

app=Flask(__name__,static_folder='static',static_url_path='')
def current_site():
 # Never emit Render's generated hostname or the www alias into canonical tags,
 # JSON-LD, QR codes, Open Graph URLs or sitemaps in production.
 return SITE if PROD else (request.host_url.rstrip('/') if has_request_context() else SITE)
app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1,x_host=1)
app.secret_key=load_persistent_session_key(DATA)
referral_serializer=URLSafeTimedSerializer(app.secret_key,salt='kenya-schools-referral-v1')
app.config.update(SESSION_TYPE='filesystem',SESSION_FILE_DIR=str(DATA/'flask_sessions'),SESSION_PERMANENT=True,PERMANENT_SESSION_LIFETIME=timedelta(hours=8),SESSION_COOKIE_NAME='schools.admin',SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=PROD,SESSION_USE_SIGNER=True,MAX_CONTENT_LENGTH=120*1024*1024)
Path(app.config['SESSION_FILE_DIR']).mkdir(parents=True,exist_ok=True)
Session(app)
limiter=Limiter(get_remote_address,app=app,default_limits=[])
DB=DATA/'schools.sqlite'
# Serialize database connections with a restore swap. Render is configured with
# one Gunicorn worker; the re-entrant lock also protects the eight request threads.
DB_LOCK=threading.RLock()

@contextmanager
def conn():
 with DB_LOCK:
  c=sqlite3.connect(DB,timeout=30)
  c.row_factory=sqlite3.Row
  c.execute('PRAGMA foreign_keys=ON')
  c.execute('PRAGMA busy_timeout=30000')
  try:
   yield c
   c.commit()
  except Exception:
   c.rollback()
   raise
  finally:
   c.close()
SCHEMA=r'''
  CREATE TABLE IF NOT EXISTS schools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT 'school',
    ownership TEXT DEFAULT '',
    levels TEXT DEFAULT '',
    county TEXT DEFAULT '',
    town TEXT DEFAULT '',
    accommodation TEXT DEFAULT '',
    gender TEXT DEFAULT '',
    curriculum TEXT DEFAULT '',
    senior_school_cluster TEXT DEFAULT '',
    fees_range TEXT DEFAULT '',
    address TEXT DEFAULT '',
    latitude REAL,
    longitude REAL,
    phone TEXT DEFAULT '',
    whatsapp TEXT DEFAULT '',
    email TEXT DEFAULT '',
    website TEXT DEFAULT '',
    description TEXT DEFAULT '',
    logo_path TEXT DEFAULT '',
    cover_path TEXT DEFAULT '',
    video_url TEXT DEFAULT '',
    trust_status TEXT NOT NULL DEFAULT 'unverified',
    promotion_tier TEXT NOT NULL DEFAULT 'none',
    status TEXT NOT NULL DEFAULT 'pending',
    source_note TEXT DEFAULT '',
    is_seeded INTEGER NOT NULL DEFAULT 0,
    views INTEGER NOT NULL DEFAULT 0,
    posted_at TEXT DEFAULT '',
    expires_at TEXT DEFAULT '',
    last_renewed_at TEXT DEFAULT '',
    last_featured_at TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS properties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    property_type TEXT DEFAULT 'Hostel',
    institution TEXT DEFAULT '',
    county TEXT DEFAULT '',
    town TEXT DEFAULT '',
    price TEXT DEFAULT '',
    contact TEXT DEFAULT '',
    description TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS enquiries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    school_id INTEGER,
    name TEXT NOT NULL,
    email TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (school_id) REFERENCES schools(id)
  );

  CREATE TABLE IF NOT EXISTS admin_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL DEFAULT 'error',
    message TEXT NOT NULL,
    route TEXT DEFAULT '',
    stack TEXT DEFAULT '',
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    record_type TEXT DEFAULT '',
    record_id INTEGER,
    detail TEXT DEFAULT '',
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY,
    sess TEXT NOT NULL,
    expires_at INTEGER NOT NULL
  );

  CREATE TABLE IF NOT EXISTS visitor_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    visitor_key TEXT NOT NULL,
    user_agent TEXT DEFAULT '',
    referrer TEXT DEFAULT '',
    created_at TEXT NOT NULL
  );
  CREATE TABLE IF NOT EXISTS site_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
  );
  CREATE TABLE IF NOT EXISTS contact_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL
  );
  CREATE TABLE IF NOT EXISTS message_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_type TEXT NOT NULL CHECK(message_type IN ('enquiry','portal','contact')),
    message_id INTEGER NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('email','whatsapp')),
    recipient TEXT NOT NULL DEFAULT '',
    reply_text TEXT NOT NULL,
    created_at TEXT NOT NULL
  );
  CREATE INDEX IF NOT EXISTS idx_message_replies_lookup ON message_replies(message_type,message_id,created_at);
  CREATE TABLE IF NOT EXISTS customer_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT DEFAULT '',
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(phone)
  );
  CREATE TABLE IF NOT EXISTS payment_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER,
    purpose TEXT NOT NULL,
    tier TEXT DEFAULT '',
    duration_days INTEGER NOT NULL DEFAULT 30,
    amount TEXT DEFAULT '',
    reference TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    paid_at TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(account_id) REFERENCES customer_accounts(id)
  );

  CREATE TABLE IF NOT EXISTS portal_enquiries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_name TEXT NOT NULL,
    institution TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT DEFAULT '',
    message TEXT DEFAULT '',
    created_at TEXT NOT NULL
  );


  CREATE TABLE IF NOT EXISTS message_thread_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_type TEXT NOT NULL CHECK(message_type IN ('enquiry','portal','contact')),
    message_id INTEGER NOT NULL,
    sender_type TEXT NOT NULL CHECK(sender_type IN ('admin','visitor')),
    reply_text TEXT NOT NULL,
    edited_at TEXT DEFAULT '',
    created_at TEXT NOT NULL
  );
  CREATE INDEX IF NOT EXISTS idx_message_thread_lookup ON message_thread_replies(message_type,message_id,created_at);
  CREATE TABLE IF NOT EXISTS message_access (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_type TEXT NOT NULL CHECK(message_type IN ('enquiry','portal','contact')),
    message_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    UNIQUE(message_type,message_id)
  );
  CREATE TABLE IF NOT EXISTS site_ads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    subtitle TEXT DEFAULT '',
    image_path TEXT DEFAULT '',
    target_url TEXT NOT NULL,
    slot TEXT NOT NULL CHECK(slot IN ('left','right')),
    sort_order INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    starts_at TEXT DEFAULT '',
    ends_at TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
  );
  CREATE TABLE IF NOT EXISTS site_ad_clicks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(ad_id) REFERENCES site_ads(id) ON DELETE CASCADE
  );
  CREATE INDEX IF NOT EXISTS idx_site_ad_clicks_ad ON site_ad_clicks(ad_id,created_at);
  CREATE TABLE IF NOT EXISTS site_ad_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    before_json TEXT DEFAULT '',
    after_json TEXT DEFAULT '',
    changed_by TEXT DEFAULT 'admin',
    created_at TEXT NOT NULL
  );
  CREATE INDEX IF NOT EXISTS idx_site_ad_versions_ad ON site_ad_versions(ad_id,created_at DESC);
  CREATE TABLE IF NOT EXISTS site_ad_impressions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id INTEGER NOT NULL,
    slot TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
  );
  CREATE INDEX IF NOT EXISTS idx_site_ad_impressions_ad ON site_ad_impressions(ad_id,created_at);
  CREATE TABLE IF NOT EXISTS site_ad_scenes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id INTEGER NOT NULL,
    title TEXT DEFAULT '',
    subtitle TEXT DEFAULT '',
    image_path TEXT DEFAULT '',
    video_path TEXT DEFAULT '',
    target_url TEXT DEFAULT '',
    duration_seconds INTEGER NOT NULL DEFAULT 8,
    sort_order INTEGER NOT NULL DEFAULT 0,
    transition TEXT NOT NULL DEFAULT 'fade',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(ad_id) REFERENCES site_ads(id) ON DELETE CASCADE
  );
  CREATE INDEX IF NOT EXISTS idx_site_ad_scenes_order ON site_ad_scenes(ad_id,sort_order,id);
  CREATE TABLE IF NOT EXISTS school_claim_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    school_id INTEGER NOT NULL,
    contact_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    email TEXT DEFAULT '',
    evidence_url TEXT DEFAULT '',
    message TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
    created_at TEXT NOT NULL,
    reviewed_at TEXT DEFAULT '',
    FOREIGN KEY(school_id) REFERENCES schools(id) ON DELETE CASCADE
  );
  CREATE INDEX IF NOT EXISTS idx_school_claim_status ON school_claim_requests(status,created_at);
  CREATE TABLE IF NOT EXISTS school_claim_passwords (
    claim_id INTEGER PRIMARY KEY, password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(claim_id) REFERENCES school_claim_requests(id) ON DELETE CASCADE
  );
  CREATE TABLE IF NOT EXISTS school_owner_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, school_id INTEGER NOT NULL UNIQUE,
    phone TEXT NOT NULL, email TEXT DEFAULT '', password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, last_login_at TEXT DEFAULT '',
    FOREIGN KEY(school_id) REFERENCES schools(id) ON DELETE CASCADE
  );
  CREATE INDEX IF NOT EXISTS idx_school_owner_phone ON school_owner_accounts(phone,active);
  CREATE TABLE IF NOT EXISTS school_owner_update_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, school_id INTEGER NOT NULL, owner_id INTEGER NOT NULL,
    changes_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
    reviewed_at TEXT DEFAULT '', FOREIGN KEY(school_id) REFERENCES schools(id) ON DELETE CASCADE,
    FOREIGN KEY(owner_id) REFERENCES school_owner_accounts(id) ON DELETE CASCADE
  );
  CREATE TABLE IF NOT EXISTS school_intake_notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, school_id INTEGER NOT NULL, owner_id INTEGER NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, start_date TEXT DEFAULT '', end_date TEXT DEFAULT '',
    application_url TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
    reviewed_at TEXT DEFAULT '', FOREIGN KEY(school_id) REFERENCES schools(id) ON DELETE CASCADE,
    FOREIGN KEY(owner_id) REFERENCES school_owner_accounts(id) ON DELETE CASCADE
  );

  CREATE TABLE IF NOT EXISTS institution_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    school_id INTEGER NOT NULL,
    reviewer_name TEXT NOT NULL,
    relationship TEXT NOT NULL DEFAULT 'Other',
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    review_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
    created_at TEXT NOT NULL,
    moderated_at TEXT DEFAULT '',
    FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
  );
  CREATE TABLE IF NOT EXISTS referral_partners (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE,
    email TEXT DEFAULT '',
    code TEXT NOT NULL UNIQUE,
    dashboard_token_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paused')),
    created_at TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS school_referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referrer_id INTEGER NOT NULL,
    school_id INTEGER NOT NULL UNIQUE,
    account_id INTEGER UNIQUE,
    referral_code TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'registered' CHECK(status IN ('registered','converted','disqualified')),
    created_at TEXT NOT NULL,
    converted_at TEXT DEFAULT '',
    FOREIGN KEY(referrer_id) REFERENCES referral_partners(id),
    FOREIGN KEY(school_id) REFERENCES schools(id) ON DELETE CASCADE,
    FOREIGN KEY(account_id) REFERENCES customer_accounts(id)
  );

  CREATE TABLE IF NOT EXISTS referral_rewards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id INTEGER NOT NULL UNIQUE,
    payment_record_id INTEGER NOT NULL UNIQUE,
    amount_kes INTEGER NOT NULL DEFAULT 1000 CHECK(amount_kes=1000),
    status TEXT NOT NULL DEFAULT 'pending_clearance' CHECK(status IN ('pending_clearance','payable','paid','void','reversal_review')),
    earned_at TEXT NOT NULL,
    available_at TEXT NOT NULL,
    paid_at TEXT DEFAULT '',
    payout_reference TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    FOREIGN KEY(referral_id) REFERENCES school_referrals(id),
    FOREIGN KEY(payment_record_id) REFERENCES payment_records(id)
  );
'''
def migrate_schema(c):
 # This helper is local because the schema migration runs during module import,
 # before the general now() helper is defined below.
 migration_timestamp=datetime.now(timezone.utc).isoformat()
 c.execute('PRAGMA journal_mode=WAL')
 c.executescript(SCHEMA)
 # Global Opportunities tables are additive. Existing school, photo, advert,
 # owner and payment tables are deliberately left untouched.
 c.executescript("""
 CREATE TABLE IF NOT EXISTS global_applicant_intakes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  reference TEXT NOT NULL UNIQUE,
  full_name TEXT NOT NULL,
  email TEXT NOT NULL,
  phone TEXT NOT NULL,
  pathway TEXT NOT NULL,
  highest_qualification TEXT DEFAULT '',
  qualification_subject TEXT DEFAULT '',
  target_course_or_role TEXT DEFAULT '',
  experience_level TEXT DEFAULT '',
  english_level TEXT DEFAULT '',
  funding_need TEXT DEFAULT '',
  preferred_start TEXT DEFAULT '',
  preferred_countries_json TEXT NOT NULL DEFAULT '[]',
  plan_interest TEXT DEFAULT '',
  consent_at TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'new',
  admin_note TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
 );
 CREATE INDEX IF NOT EXISTS idx_global_applicants_status ON global_applicant_intakes(status,created_at);
 CREATE INDEX IF NOT EXISTS idx_global_applicants_pathway ON global_applicant_intakes(pathway,created_at);
 CREATE TABLE IF NOT EXISTS global_provider_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  reference TEXT NOT NULL UNIQUE,
  organisation_name TEXT NOT NULL,
  provider_type TEXT NOT NULL,
  country TEXT NOT NULL,
  contact_name TEXT NOT NULL,
  official_email TEXT NOT NULL,
  official_phone TEXT NOT NULL,
  website TEXT DEFAULT '',
  registration_reference TEXT DEFAULT '',
  offer_type TEXT NOT NULL,
  offer_summary TEXT NOT NULL,
  consent_at TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  admin_note TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
 );
 CREATE INDEX IF NOT EXISTS idx_global_providers_status ON global_provider_requests(status,created_at);
 CREATE TABLE IF NOT EXISTS global_provider_accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  provider_request_id INTEGER NOT NULL UNIQUE,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash BLOB NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  last_login_at TEXT DEFAULT '',
  FOREIGN KEY(provider_request_id) REFERENCES global_provider_requests(id) ON DELETE CASCADE
 );
 CREATE INDEX IF NOT EXISTS idx_global_provider_accounts_email ON global_provider_accounts(email);
 CREATE TABLE IF NOT EXISTS global_opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  provider_request_id INTEGER,
  provider_name TEXT NOT NULL,
  title TEXT NOT NULL,
  opportunity_type TEXT NOT NULL,
  country TEXT NOT NULL,
  institution_or_employer TEXT NOT NULL,
  programme_or_role TEXT DEFAULT '',
  study_level TEXT DEFAULT '',
  field_or_sector TEXT DEFAULT '',
  funding_or_salary TEXT DEFAULT '',
  eligibility_summary TEXT NOT NULL,
  deadline TEXT DEFAULT '',
  official_url TEXT NOT NULL,
  summary TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft',
  verified_by TEXT DEFAULT '',
  verified_at TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(provider_request_id) REFERENCES global_provider_requests(id) ON DELETE SET NULL
 );
 CREATE INDEX IF NOT EXISTS idx_global_opportunities_public ON global_opportunities(status,country,opportunity_type,deadline);
 CREATE TABLE IF NOT EXISTS global_service_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,
  record_type TEXT NOT NULL,
  record_id INTEGER,
  detail TEXT DEFAULT '',
  created_at TEXT NOT NULL
 );
 CREATE INDEX IF NOT EXISTS idx_global_service_audit_created ON global_service_audit(created_at);
 """)
 # Release 22: additive global-opportunities engine and applicant account security.
 c.executescript("""
 CREATE TABLE IF NOT EXISTS global_matches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, applicant_id INTEGER NOT NULL, opportunity_id INTEGER NOT NULL,
  match_score INTEGER NOT NULL DEFAULT 0, match_reason TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending_review', created_at TEXT NOT NULL, reviewed_at TEXT DEFAULT '', notified_at TEXT DEFAULT '',
  UNIQUE(applicant_id,opportunity_id),
  FOREIGN KEY(applicant_id) REFERENCES global_applicant_intakes(id) ON DELETE CASCADE,
  FOREIGN KEY(opportunity_id) REFERENCES global_opportunities(id) ON DELETE CASCADE
 );
 CREATE INDEX IF NOT EXISTS idx_global_matches_review ON global_matches(status,created_at);
 CREATE INDEX IF NOT EXISTS idx_global_matches_applicant ON global_matches(applicant_id,status);
 CREATE TABLE IF NOT EXISTS global_payment_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, applicant_id INTEGER NOT NULL, request_reference TEXT NOT NULL UNIQUE,
  plan_code TEXT NOT NULL, amount_kes INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'requested',
  payment_method TEXT NOT NULL DEFAULT 'manual', submitted_reference TEXT DEFAULT '', applicant_note TEXT DEFAULT '',
  admin_note TEXT DEFAULT '', created_at TEXT NOT NULL, submitted_at TEXT DEFAULT '', confirmed_at TEXT DEFAULT '', reviewed_by TEXT DEFAULT '',
  FOREIGN KEY(applicant_id) REFERENCES global_applicant_intakes(id) ON DELETE CASCADE
 );
 CREATE INDEX IF NOT EXISTS idx_global_payments_status ON global_payment_requests(status,created_at);
 CREATE TABLE IF NOT EXISTS global_feed_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_name TEXT NOT NULL, feed_url TEXT NOT NULL, country TEXT NOT NULL,
  opportunity_type TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, last_checked_at TEXT DEFAULT '',
  last_success_at TEXT DEFAULT '', last_error TEXT DEFAULT '', items_imported INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
 );
 CREATE TABLE IF NOT EXISTS global_notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, applicant_id INTEGER NOT NULL, match_id INTEGER, channel TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued', recipient TEXT DEFAULT '', subject TEXT DEFAULT '', detail TEXT DEFAULT '',
  created_at TEXT NOT NULL, sent_at TEXT DEFAULT '',
  FOREIGN KEY(applicant_id) REFERENCES global_applicant_intakes(id) ON DELETE CASCADE,
  FOREIGN KEY(match_id) REFERENCES global_matches(id) ON DELETE SET NULL
 );
 CREATE INDEX IF NOT EXISTS idx_global_notifications_status ON global_notifications(status,created_at);
 CREATE TABLE IF NOT EXISTS global_engine_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_type TEXT NOT NULL DEFAULT 'scheduled', status TEXT NOT NULL DEFAULT 'running',
  feeds_checked INTEGER NOT NULL DEFAULT 0, items_imported INTEGER NOT NULL DEFAULT 0, matches_created INTEGER NOT NULL DEFAULT 0,
  errors_count INTEGER NOT NULL DEFAULT 0, summary TEXT DEFAULT '', started_at TEXT NOT NULL, finished_at TEXT DEFAULT ''
 );
 CREATE TABLE IF NOT EXISTS global_recovery_tokens (
  id INTEGER PRIMARY KEY AUTOINCREMENT, applicant_id INTEGER NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  purpose TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT DEFAULT '', created_at TEXT NOT NULL,
  FOREIGN KEY(applicant_id) REFERENCES global_applicant_intakes(id) ON DELETE CASCADE
 );
 CREATE INDEX IF NOT EXISTS idx_global_recovery_applicant ON global_recovery_tokens(applicant_id,expires_at);
 CREATE TABLE IF NOT EXISTS global_application_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, applicant_id INTEGER NOT NULL, match_id INTEGER NOT NULL,
  request_reference TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'received', applicant_note TEXT DEFAULT '',
  admin_note TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(applicant_id,match_id),
  FOREIGN KEY(applicant_id) REFERENCES global_applicant_intakes(id) ON DELETE CASCADE,
  FOREIGN KEY(match_id) REFERENCES global_matches(id) ON DELETE CASCADE
 );
 CREATE INDEX IF NOT EXISTS idx_global_application_requests_status ON global_application_requests(status,created_at);
 CREATE TABLE IF NOT EXISTS institution_suggestions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, institution_name TEXT NOT NULL, category TEXT NOT NULL,
  ownership TEXT DEFAULT 'Unconfirmed', county TEXT NOT NULL, town TEXT DEFAULT '',
  website TEXT DEFAULT '', source_url TEXT DEFAULT '', details TEXT DEFAULT '',
  submitter_name TEXT DEFAULT '', submitter_email TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
  admin_note TEXT DEFAULT '', created_at TEXT NOT NULL, reviewed_at TEXT DEFAULT '', published_school_id INTEGER
 );
 CREATE INDEX IF NOT EXISTS idx_institution_suggestions_status ON institution_suggestions(status,created_at);
 """)
 _global_additions={
  'global_applicant_intakes': {
   'account_id': "TEXT DEFAULT ''", 'password_hash': "BLOB", 'security_question': "TEXT DEFAULT ''",
   'security_answer_hash': "BLOB", 'login_failed_attempts': "INTEGER NOT NULL DEFAULT 0",
   'login_locked_until': "TEXT DEFAULT ''", 'recovery_failed_attempts': "INTEGER NOT NULL DEFAULT 0",
   'recovery_locked_until': "TEXT DEFAULT ''", 'admin_recovery_hash': "TEXT DEFAULT ''",
   'admin_recovery_expires_at': "TEXT DEFAULT ''", 'grade_or_result': "TEXT DEFAULT ''",
   'budget_range': "TEXT DEFAULT ''", 'budget_comfort_kes': "INTEGER NOT NULL DEFAULT 0", 'budget_max_kes': "INTEGER NOT NULL DEFAULT 0", 'budget_basis': "TEXT NOT NULL DEFAULT 'annual'", 'monitoring_status': "TEXT NOT NULL DEFAULT 'awaiting_review'",
   'plan_code': "TEXT DEFAULT ''", 'payment_state': "TEXT NOT NULL DEFAULT 'not_requested'",
   'monitoring_starts_at': "TEXT DEFAULT ''", 'monitoring_ends_at': "TEXT DEFAULT ''",
   'credits_total': "INTEGER NOT NULL DEFAULT 0", 'credits_used': "INTEGER NOT NULL DEFAULT 0",
   'last_match_check_at': "TEXT DEFAULT ''", 'admin_approved_at': "TEXT DEFAULT ''"
  },
  'global_provider_requests': {'membership_fee_kes': "INTEGER NOT NULL DEFAULT 0"},
  'global_opportunities': {
   'source_feed_id': "INTEGER", 'source_guid': "TEXT DEFAULT ''", 'source_url': "TEXT DEFAULT ''",
   'external_published_at': "TEXT DEFAULT ''", 'estimated_cost_kes': "INTEGER NOT NULL DEFAULT 0", 'cost_basis': "TEXT NOT NULL DEFAULT 'unknown'", 'confirmed_funding_kes': "INTEGER NOT NULL DEFAULT 0", 'funding_status': "TEXT NOT NULL DEFAULT 'none'"
  },
  'global_matches': {
   'budget_fit': "TEXT NOT NULL DEFAULT 'unknown'", 'net_cost_kes': "INTEGER NOT NULL DEFAULT 0", 'budget_basis': "TEXT NOT NULL DEFAULT 'unknown'"
  },
  'global_feed_sources': {
   'source_category': "TEXT NOT NULL DEFAULT 'other'", 'source_kind': "TEXT NOT NULL DEFAULT 'auto'",
   'failure_streak': "INTEGER NOT NULL DEFAULT 0", 'last_error_at': "TEXT DEFAULT ''",
   'last_item_seen_at': "TEXT DEFAULT ''", 'last_http_status': "INTEGER NOT NULL DEFAULT 0"
  }
 }
 for _table,_cols in _global_additions.items():
  _existing={r['name'] for r in c.execute(f'PRAGMA table_info({_table})').fetchall()}
  for _col,_definition in _cols.items():
   if _col not in _existing:c.execute(f'ALTER TABLE {_table} ADD COLUMN {_col} {_definition}')
 c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_global_applicant_account_id ON global_applicant_intakes(account_id) WHERE account_id IS NOT NULL AND account_id<>''")
 c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_global_feed_item_unique ON global_opportunities(source_feed_id,source_guid) WHERE source_feed_id IS NOT NULL AND source_guid<>''")
 c.execute("CREATE INDEX IF NOT EXISTS idx_global_feed_health ON global_feed_sources(active,last_checked_at,failure_streak)")
 for _key,_value in [
  ('global_study_authorized','1'),
  ('global_employment_authorized','1'),
  ('global_plans_active','1'),('global_plan_basic_price','600'),('global_plan_vip_price','1500'),
  ('global_plan_vvip_price','2500'),('global_monitoring_days','180'),('global_engine_interval_minutes','60'),
  ('global_partner_institution_fee','30000'),('global_partner_sponsor_fee','25000'),
  ('global_partner_employer_fee','35000'),('global_partner_licensed_agency_fee','50000')]:
  c.execute('INSERT OR IGNORE INTO site_settings(key,value) VALUES(?,?)',(_key,_value))
 c.execute("DELETE FROM site_settings WHERE key IN ('global_study_authorization_reference','global_employment_authorization_reference')")
 controls_migrated=c.execute("SELECT value FROM site_settings WHERE key='global_operating_controls_v1'").fetchone()
 if not controls_migrated:
  # These controls previously defaulted to off unless licence references were entered.
  # Enable them once so the administrator can test immediately; future manual off/on choices persist.
  for _control in ('global_study_authorized','global_employment_authorized','global_plans_active'):
   c.execute("UPDATE site_settings SET value='1' WHERE key=? AND value='0'",(_control,))
  c.execute("INSERT INTO site_settings(key,value) VALUES('global_operating_controls_v1','done')")
 # Start with a few official scholarship, study and employer portals. Each discovered
 # link is inserted as a private draft; it is never published without admin review.
 starter_sources=(
  ('DAAD Scholarships','https://www.daad.de/en/studying-in-germany/scholarships/','Germany','scholarship','scholarship_organisation'),
  ('Chevening Kenya','https://www.chevening.org/scholarship/kenya/','United Kingdom','scholarship','scholarship_organisation'),
  ('Commonwealth Scholarship Commission','https://cscuk.fcdo.gov.uk/about-us/scholarships','United Kingdom','scholarship','scholarship_organisation'),
  ('Erasmus Mundus Joint Masters','https://erasmus-plus.ec.europa.eu/opportunities/individuals/students/erasmus-mundus-joint-masters','Global / multiple destinations','scholarship','scholarship_organisation'),
  ('United Nations Careers','https://careers.un.org/jobsearch?language=en','Global / multiple destinations','employment','employer'),
  ('WHO Careers','https://www.who.int/careers/apply-for-a-position','Global / multiple destinations','employment','employer'),
  ('EURAXESS Jobs & Opportunities','https://euraxess.ec.europa.eu/jobs','Global / multiple destinations','employment','approved_recruiter'),
  ('Australia Awards Scholarships','https://www.dfat.gov.au/people-to-people/australia-awards/australia-awards-scholarships','Australia','scholarship','government_portal'),
  ('Manaaki New Zealand Scholarships','https://www.nzscholarships.govt.nz/','New Zealand','scholarship','government_portal'),
  ('Oxford Graduate Scholarships','https://www.ox.ac.uk/admissions/graduate/fees-and-funding/funding/scholarships','United Kingdom','scholarship','official_university'),
  ('Cambridge Postgraduate Funding','https://www.postgraduate.study.cam.ac.uk/funding','United Kingdom','scholarship','official_university'),
 )
 for _source in starter_sources:
  if not c.execute('SELECT 1 FROM global_feed_sources WHERE lower(feed_url)=lower(?)',(_source[1],)).fetchone():
   c.execute("INSERT INTO global_feed_sources(source_name,feed_url,country,opportunity_type,source_category,source_kind,active,created_at) VALUES(?,?,?,?,?,'auto',1,?)",(*_source, migration_timestamp))
 school_cols=[r['name'] for r in c.execute('PRAGMA table_info(schools)')]
 if 'senior_school_cluster' not in school_cols:
  c.execute("ALTER TABLE schools ADD COLUMN senior_school_cluster TEXT DEFAULT ''")
 # Recover the cluster from the existing imported C1 source records without
 # changing any school profile's other curriculum information.
 c.execute("UPDATE schools SET senior_school_cluster='C1' WHERE COALESCE(senior_school_cluster,'')='' AND (curriculum LIKE '%Senior School (C1)%' OR levels='C1 Senior Secondary')")
 # Admin inbox read markers are additive. Seed existing conversations as already
 # seen so a deployment does not suddenly report historic messages as new.
 c.execute("""CREATE TABLE IF NOT EXISTS admin_message_reads (
  message_type TEXT NOT NULL, message_id INTEGER NOT NULL,
  last_seen_reply_id INTEGER NOT NULL DEFAULT 0, last_seen_at TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(message_type,message_id))""")
 reply_cols=[r['name'] for r in c.execute('PRAGMA table_info(message_thread_replies)')]
 if 'edited_at' not in reply_cols:
  c.execute("ALTER TABLE message_thread_replies ADD COLUMN edited_at TEXT DEFAULT ''")
 reads_seeded=c.execute("SELECT value FROM site_settings WHERE key='admin_message_reads_seed_v1'").fetchone()
 if not reads_seeded:
  for kind,table in [('enquiry','enquiries'),('portal','portal_enquiries'),('contact','contact_messages')]:
   for source in c.execute(f'SELECT id FROM {table}').fetchall():
    last_visitor=c.execute("SELECT COALESCE(MAX(id),0) FROM message_thread_replies WHERE message_type=? AND message_id=? AND sender_type='visitor'",(kind,source['id'])).fetchone()[0]
    c.execute('INSERT OR IGNORE INTO admin_message_reads(message_type,message_id,last_seen_reply_id,last_seen_at) VALUES(?,?,?,?)',(kind,source['id'],last_visitor,migration_timestamp))
  c.execute("INSERT OR REPLACE INTO site_settings(key,value) VALUES('admin_message_reads_seed_v1','done')")
 for table,col,definition in [('schools','photos_json',"TEXT DEFAULT '[]'"),('schools','whatsapp',"TEXT DEFAULT ''"),('schools','latitude','REAL'),('schools','longitude','REAL'),('schools','campus_name',"TEXT DEFAULT ''"),('schools','parent_institution_id','INTEGER'),('schools','promotion_expires_at',"TEXT DEFAULT ''"),('schools','requested_tier',"TEXT DEFAULT 'none'"),('schools','requested_duration_days','INTEGER NOT NULL DEFAULT 30'),('schools','owner_account_id',"INTEGER"),('schools','manual_featured_rank','INTEGER NOT NULL DEFAULT 0'),('properties','owner_account_id',"INTEGER"),('payment_records','school_id',"INTEGER"),('payment_records','referral_id',"INTEGER"),('payment_records','duration_days','INTEGER NOT NULL DEFAULT 30'),('payment_records','paid_at',"TEXT DEFAULT ''"),('payment_records','portal_enquiry_id','INTEGER'),('portal_enquiries','tracking_code',"TEXT DEFAULT ''"),('portal_enquiries','access_token_hash',"TEXT DEFAULT ''"),('portal_enquiries','requirements_json',"TEXT DEFAULT '{}'"),('portal_enquiries','quote_breakdown_json',"TEXT DEFAULT '{}'"),('portal_enquiries','quote_total','INTEGER'),('portal_enquiries','deposit_amount','INTEGER'),('portal_enquiries','deposit_paid_at',"TEXT DEFAULT ''"),('portal_enquiries','portal_status',"TEXT NOT NULL DEFAULT 'new'"),('portal_enquiries','progress_note',"TEXT DEFAULT ''"),('portal_enquiries','portal_url',"TEXT DEFAULT ''"),('portal_enquiries','updated_at',"TEXT DEFAULT ''"),('portal_enquiries','deleted_at',"TEXT DEFAULT ''"),('enquiries','deleted_at',"TEXT DEFAULT ''"),('contact_messages','deleted_at',"TEXT DEFAULT ''"),('site_ads','subtitle',"TEXT DEFAULT ''"),('site_ads','image_path',"TEXT DEFAULT ''"),('site_ads','video_path',"TEXT DEFAULT ''"),('site_ads','target_url',"TEXT DEFAULT ''"),('site_ads','slot',"TEXT NOT NULL DEFAULT 'left'"),('site_ads','placement',"TEXT NOT NULL DEFAULT ''"),('site_ads','sort_order','INTEGER NOT NULL DEFAULT 0'),('site_ads','active','INTEGER NOT NULL DEFAULT 1'),('site_ads','starts_at',"TEXT DEFAULT ''"),('site_ads','ends_at',"TEXT DEFAULT ''"),('site_ads','created_at',"TEXT DEFAULT ''"),('site_ads','updated_at',"TEXT DEFAULT ''")]:
  cols=[r['name'] for r in c.execute(f'PRAGMA table_info({table})')]
  if col not in cols: c.execute(f'ALTER TABLE {table} ADD COLUMN {col} {definition}')
 c.execute("CREATE INDEX IF NOT EXISTS idx_schools_parent_institution ON schools(parent_institution_id,status)")
 # Add a third advert placement without rebuilding the legacy site_ads table.
 # The original slot column remains left/right for backwards compatibility;
 # placement independently identifies four public advertising screens.
 c.execute("UPDATE site_ads SET placement=CASE WHEN slot='left' THEN 'screen1' ELSE 'screen2' END WHERE COALESCE(placement,'')=''")
 c.execute("CREATE INDEX IF NOT EXISTS idx_site_ads_placement ON site_ads(placement,active,sort_order)")
 c.execute("""CREATE TABLE IF NOT EXISTS site_ad_scenes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ad_id INTEGER NOT NULL, title TEXT DEFAULT '', subtitle TEXT DEFAULT '',
  image_path TEXT DEFAULT '', video_path TEXT DEFAULT '', target_url TEXT DEFAULT '',
  duration_seconds INTEGER NOT NULL DEFAULT 8, sort_order INTEGER NOT NULL DEFAULT 0,
  transition TEXT NOT NULL DEFAULT 'fade', font_family TEXT NOT NULL DEFAULT 'modern', text_animation TEXT NOT NULL DEFAULT 'fade-up', layout_style TEXT NOT NULL DEFAULT 'cinematic', text_position TEXT NOT NULL DEFAULT 'left', text_color TEXT NOT NULL DEFAULT '#ffffff', title_size INTEGER NOT NULL DEFAULT 38, subtitle_size INTEGER NOT NULL DEFAULT 18, background_color TEXT NOT NULL DEFAULT '#10283f', text_delay INTEGER NOT NULL DEFAULT 0, title_x INTEGER NOT NULL DEFAULT 8, title_y INTEGER NOT NULL DEFAULT 38, subtitle_x INTEGER NOT NULL DEFAULT 8, subtitle_y INTEGER NOT NULL DEFAULT 57, qr_url TEXT NOT NULL DEFAULT '', qr_x INTEGER NOT NULL DEFAULT 88, qr_y INTEGER NOT NULL DEFAULT 82, media_fit TEXT NOT NULL DEFAULT 'cover', media_x INTEGER NOT NULL DEFAULT 50, media_y INTEGER NOT NULL DEFAULT 50, text_alignment TEXT NOT NULL DEFAULT 'left', cta_text TEXT NOT NULL DEFAULT 'Discover this school', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  FOREIGN KEY(ad_id) REFERENCES site_ads(id) ON DELETE CASCADE)""")
 c.execute("CREATE INDEX IF NOT EXISTS idx_site_ad_scenes_order ON site_ad_scenes(ad_id,sort_order,id)")
 # Visual creative controls are additive; existing adverts keep safe defaults.
 for col,definition in [('font_family',"TEXT NOT NULL DEFAULT 'modern'"),('text_animation',"TEXT NOT NULL DEFAULT 'fade-up'"),('layout_style',"TEXT NOT NULL DEFAULT 'cinematic'"),('text_position',"TEXT NOT NULL DEFAULT 'left'"),('text_color',"TEXT NOT NULL DEFAULT '#ffffff'"),('title_size','INTEGER NOT NULL DEFAULT 38'),('subtitle_size','INTEGER NOT NULL DEFAULT 18'),('background_color',"TEXT NOT NULL DEFAULT '#10283f'"),('text_delay','INTEGER NOT NULL DEFAULT 0'),('title_x','INTEGER NOT NULL DEFAULT 8'),('title_y','INTEGER NOT NULL DEFAULT 38'),('subtitle_x','INTEGER NOT NULL DEFAULT 8'),('subtitle_y','INTEGER NOT NULL DEFAULT 57'),('qr_url',"TEXT NOT NULL DEFAULT ''"),('qr_x','INTEGER NOT NULL DEFAULT 88'),('qr_y','INTEGER NOT NULL DEFAULT 82'),('media_fit',"TEXT NOT NULL DEFAULT 'cover'"),('media_x','INTEGER NOT NULL DEFAULT 50'),('media_y','INTEGER NOT NULL DEFAULT 50'),('text_alignment',"TEXT NOT NULL DEFAULT 'left'"),('cta_text',"TEXT NOT NULL DEFAULT 'Discover this school'")]:
  cols=[r['name'] for r in c.execute('PRAGMA table_info(site_ad_scenes)')]
  if col not in cols: c.execute(f'ALTER TABLE site_ad_scenes ADD COLUMN {col} {definition}')
 # First-party house campaigns: fill only empty screen slots; never replace an existing advertiser.
 house_campaigns = [
  ('Kenya Schools · Screen 01 campaign','Give your institution a featured place on Kenya Schools.','screen1','left',0,[('Your school deserves the spotlight','Show families what makes your institution distinctive.','/images/ads/screen01-01.svg',7,'fade'),('Show families what makes you exceptional','Build a richer story with images, video and multiple scenes.','/images/ads/screen01-02.svg',12,'slide'),('Own the first impression','Ask about advertising on Screen 01.','/images/ads/screen01-03.svg',9,'fade')]),
  ('Kenya Schools · Screen 02 campaign','Help more families discover your institution.','screen2','right',0,[('Be easier to discover','Put your school in front of families exploring their options.','/images/ads/screen02-01.svg',6,'slide'),('Make your profile work harder','Bring your campus, programmes and story together.','/images/ads/screen02-02.svg',10,'fade'),('Take your place in the spotlight','Explore advertising on Screen 02.','/images/ads/screen02-03.svg',8,'cut')]),
  ('Kenya Schools · Screen 03','A dedicated space for school admissions and updates.','screen3','right',0,[('Admissions are open','Show families the next step in your school journey.','/images/ads/screen03-01.svg',5,'fade'),('Discover a school worth knowing','Real campus stories, useful information and school life.','/images/ads/screen03-02.svg',9,'slide'),('Bring your school into view','Reach families exploring education options.','/images/ads/screen03-03.svg',13,'fade')]),
  ('Kenya Schools · Screen 04','A second independent advertising space.','screen4','right',1,[('Your next chapter starts here','Share an intake, open day or school announcement.','/images/ads/screen03-02.svg',7,'slide'),('A closer look at campus life','Let families discover what makes your institution distinctive.','/images/ads/screen03-03.svg',10,'fade'),('Advertise with Kenya Schools','Put your institution in front of active education seekers.','/images/ads/screen03-01.svg',6,'cut')])]
 c.execute("UPDATE site_ads SET title='Kenya Schools · Screen 01 campaign',subtitle='Give your institution a featured place on Kenya Schools.' WHERE title='Kenya Schools · VVIP spotlight' AND placement='screen1'")
 c.execute("UPDATE site_ads SET title='Kenya Schools · Screen 02 campaign',subtitle='Help more families discover your institution.' WHERE title='Kenya Schools · VIP discovery' AND placement='screen2'")
 # Vary scene lengths on first-party house campaigns only. Advertiser timing is never changed.
 c.execute("UPDATE site_ad_scenes SET duration_seconds=(SELECT CASE site_ads.placement WHEN 'screen1' THEN CASE site_ad_scenes.sort_order WHEN 0 THEN 7 WHEN 1 THEN 12 ELSE 9 END WHEN 'screen2' THEN CASE site_ad_scenes.sort_order WHEN 0 THEN 6 WHEN 1 THEN 10 ELSE 8 END WHEN 'screen3' THEN CASE site_ad_scenes.sort_order WHEN 0 THEN 5 WHEN 1 THEN 9 ELSE 13 END WHEN 'screen4' THEN CASE site_ad_scenes.sort_order WHEN 0 THEN 7 WHEN 1 THEN 10 ELSE 6 END END FROM site_ads WHERE site_ads.id=site_ad_scenes.ad_id) WHERE ad_id IN (SELECT id FROM site_ads WHERE title LIKE 'Kenya Schools · Screen%')")
 for title,subtitle,placement,slot,order,scenes in house_campaigns:
  exists=c.execute("SELECT id FROM site_ads WHERE COALESCE(NULLIF(placement,''),CASE WHEN slot='left' THEN 'screen1' ELSE 'screen2' END)=? LIMIT 1",(placement,)).fetchone()
  if exists: continue
  first=scenes[0]
  cur=c.execute("INSERT INTO site_ads(title,subtitle,image_path,target_url,slot,placement,sort_order,active,starts_at,ends_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,1,'','',?,?)",(title,subtitle,first[2],'https://kenyanschools.co.ke/advertise#packages',slot,placement,order,migration_timestamp,migration_timestamp))
  ad_id=cur.lastrowid
  for idx,(scene_title,scene_subtitle,image_path,duration,transition) in enumerate(scenes):
   c.execute("INSERT INTO site_ad_scenes(ad_id,title,subtitle,image_path,video_path,target_url,duration_seconds,sort_order,transition,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(ad_id,scene_title,scene_subtitle,image_path,'','https://kenyanschools.co.ke/advertise#packages',duration,idx,transition,migration_timestamp,migration_timestamp))
 c.execute("CREATE INDEX IF NOT EXISTS idx_school_manual_featured ON schools(manual_featured_rank,status)")
 c.execute("CREATE INDEX IF NOT EXISTS idx_portal_tracking ON portal_enquiries(tracking_code)")
 c.execute("""UPDATE payment_records
  SET amount=CASE tier
    WHEN 'vip' THEN CASE duration_days WHEN 30 THEN '3000' WHEN 60 THEN '5500' WHEN 90 THEN '7500' END
    WHEN 'vvip' THEN CASE duration_days WHEN 30 THEN '6000' WHEN 60 THEN '11000' WHEN 90 THEN '15000' END
    ELSE amount END,
   status='awaiting_payment',
   notes=COALESCE(notes,'') || ' Updated to the published fixed advertising tariff.'
  WHERE purpose='Institution promotion' AND tier IN ('vip','vvip') AND status='awaiting_quote' AND (amount IS NULL OR TRIM(amount)='')""")
 # One-time clean-up: keep one copy of each exact duplicate public review.
 # Extra copies are hidden, never deleted; the admin can restore them later.
 duplicate_cleanup_done=c.execute("SELECT value FROM site_settings WHERE key='review_duplicate_cleanup_v1'").fetchone()
 if not duplicate_cleanup_done:
  c.execute("UPDATE institution_reviews SET status='rejected',moderated_at=? WHERE status='approved' AND id NOT IN (SELECT MIN(id) FROM institution_reviews WHERE status='approved' GROUP BY school_id,lower(trim(reviewer_name)),lower(trim(review_text)),rating)",(datetime.now(timezone.utc).isoformat(),))
  c.execute("INSERT INTO site_settings(key,value) VALUES('review_duplicate_cleanup_v1','done')")
 c.execute("DELETE FROM admin_errors WHERE route='/pulse_receiver' AND message LIKE '%405 Method Not Allowed%'")
 # These are known stale log entries for the sitemap connection bug just fixed,
 # and for unsupported-method probes now handled as ordinary HTTP 405 responses.
 c.execute("DELETE FROM admin_errors WHERE route='/sitemap.xml' AND message LIKE 'Cannot operate on a closed database%'")
 c.execute("DELETE FROM admin_errors WHERE route='/' AND message LIKE '405 Method Not Allowed%'")
 c.executescript("CREATE INDEX IF NOT EXISTS idx_visitors_created ON visitor_events(created_at); CREATE INDEX IF NOT EXISTS idx_visitors_path ON visitor_events(path); CREATE INDEX IF NOT EXISTS idx_schools_status_category ON schools(status, category); CREATE INDEX IF NOT EXISTS idx_schools_county ON schools(county); CREATE INDEX IF NOT EXISTS idx_schools_promotions ON schools(promotion_tier, promotion_expires_at); CREATE INDEX IF NOT EXISTS idx_reviews_school_status ON institution_reviews(school_id,status,created_at); CREATE INDEX IF NOT EXISTS idx_referral_code ON referral_partners(code); CREATE INDEX IF NOT EXISTS idx_school_referrals_referrer ON school_referrals(referrer_id,status); CREATE INDEX IF NOT EXISTS idx_referral_rewards_status ON referral_rewards(status,available_at);")
 existing_portal_prices=c.execute("SELECT COUNT(*) FROM site_settings WHERE key LIKE 'portal_%'").fetchone()[0]
 seeded=c.execute("SELECT value FROM site_settings WHERE key='portal_pricing_starter_seed_v1'").fetchone()
 if not seeded and not existing_portal_prices:
  for setting_key,amount in PORTAL_STARTER_PRICES.items():
   c.execute('INSERT OR IGNORE INTO site_settings(key,value) VALUES(?,?)',(setting_key,str(amount)))
  c.execute("INSERT OR REPLACE INTO site_settings(key,value) VALUES('portal_pricing_starter_seed_v1','done')")


with conn() as c:
 migrate_schema(c)

def portal_pricing():
    with conn() as c:
        stored={row['key']:row['value'] for row in c.execute("SELECT key,value FROM site_settings WHERE key LIKE 'portal_%'")}
    result={}; configured=[]
    for key,setting_key in PORTAL_PRICE_KEYS.items():
        raw=stored.get(setting_key,'')
        if setting_key in stored and str(raw).strip()!='': configured.append(key)
        try: result[key]=max(0,int(float(raw or 0)))
        except (TypeError,ValueError): result[key]=0
    try: result['deposit_percent']=max(10,min(100,int(float(stored.get('portal_deposit_percent',50) or 50))))
    except (TypeError,ValueError): result['deposit_percent']=50
    # A configured KES 0 is a deliberate free item; a blank setting means unknown.
    result['_configured']=configured
    return result

def calculate_portal_quote(package, selected_features, pricing=None):
    pricing=pricing or portal_pricing()
    if package not in PORTAL_PACKAGES: raise ValueError('Choose a valid portal package.')
    selected=[key for key,_label in PORTAL_FEATURES if key in set(selected_features or [])]
    base=pricing.get(package,0)
    add_ons=[{'key':key,'label':label,'amount':pricing.get(key,0)} for key,label in PORTAL_FEATURES if key in selected]
    one_time=base+sum(item['amount'] for item in add_ons)
    annual=pricing.get('annual_hosting',0)
    configured=set(pricing.get('_configured',[]))
    ready=package in configured and 'annual_hosting' in configured and all(item['key'] in configured for item in add_ons)
    deposit_percent=max(10,min(100,int(pricing.get('deposit_percent',50) or 50)))
    deposit_amount=math.ceil(one_time*deposit_percent/100) if ready else None
    return {'package':package,'package_label':PORTAL_PACKAGES[package]['label'],'base_amount':base,'features':add_ons,'one_time_total':one_time,'annual_hosting':annual,'first_year_total':one_time+annual,'deposit_percent':deposit_percent,'deposit_amount':deposit_amount,'balance_after_deposit':max(0,one_time-(deposit_amount or 0))+annual if ready else None,'pricing_configured':ready,'unconfigured_items':[key for key in [package,'annual_hosting']+[item['key'] for item in add_ons] if key not in configured]}

def issue_message_access(c, message_type, message_id):
    token=secrets.token_urlsafe(32)
    c.execute('INSERT INTO message_access(message_type,message_id,token_hash,created_at) VALUES(?,?,?,?)',(message_type,message_id,sha256(token.encode()).hexdigest(),now()))
    return token

def message_source(message_type, message_id):
    specs={'enquiry':('enquiries','name','email','phone','message',''), 'portal':('portal_enquiries','contact_name','email','phone','message',''), 'contact':('contact_messages','name','email','phone','message','subject')}
    if message_type not in specs: return None
    table,name_col,email_col,phone_col,message_col,subject_col=specs[message_type]
    with conn() as c:
        row=c.execute(f'SELECT * FROM {table} WHERE id=?',(message_id,)).fetchone()
    return dict(row) if row else None

def normalise_whatsapp(value):
    digits=re.sub(r'\D','',str(value or ''))
    if digits.startswith('0') and len(digits)==10: digits='254'+digits[1:]
    elif len(digits)==9: digits='254'+digits
    elif digits.startswith('00'): digits=digits[2:]
    return digits if 9 <= len(digits) <= 15 else ''

def active_side_ads():
    """Return scheduled campaigns with their ordered TV-style scenes for each screen."""
    t=now()
    with conn() as c:
        rows=[dict(x) for x in c.execute("SELECT * FROM site_ads WHERE COALESCE(active,1)=1 AND (COALESCE(starts_at,'')='' OR starts_at<=?) AND (COALESCE(ends_at,'')='' OR ends_at>=?) ORDER BY CASE COALESCE(NULLIF(placement,''),slot) WHEN 'screen1' THEN 1 WHEN 'left' THEN 1 WHEN 'screen2' THEN 2 WHEN 'right' THEN 2 WHEN 'screen3' THEN 3 WHEN 'screen4' THEN 4 ELSE 5 END,sort_order ASC,id DESC",(t,t)).fetchall()]
        result={'screen1':[],'screen2':[],'screen3':[],'screen4':[]}
        for row in rows:
            placement=row.get('placement') or ('screen1' if row.get('slot')=='left' else 'screen2')
            if placement not in result: continue
            scenes=[dict(x) for x in c.execute('SELECT * FROM site_ad_scenes WHERE ad_id=? ORDER BY sort_order,id',(row['id'],)).fetchall()]
            # Pre-studio adverts continue to play as a single scene without requiring a data rewrite.
            if not scenes:
                scenes=[{'id':0,'title':row.get('title',''),'subtitle':row.get('subtitle',''),'image_path':row.get('image_path',''),'video_path':row.get('video_path',''),'target_url':'','duration_seconds':8,'sort_order':0,'transition':'fade'}]
            row['placement']=placement
            row['scenes']=scenes
            result[placement].append(row)
    return result

def site_ad_snapshot(row, c=None):
    if not row: return None
    data=dict(row)
    snapshot={key:data.get(key,'') for key in ('id','title','subtitle','image_path','video_path','target_url','slot','placement','sort_order','active','starts_at','ends_at','created_at','updated_at')}
    if 'scenes' in data:
        snapshot['scenes']=data['scenes']
    elif c is not None and data.get('id'):
        snapshot['scenes']=[dict(x) for x in c.execute('SELECT id,title,subtitle,image_path,video_path,target_url,duration_seconds,sort_order,transition FROM site_ad_scenes WHERE ad_id=? ORDER BY sort_order,id',(data['id'],)).fetchall()]
    return snapshot

def store_ad_version(c, ad_id, action, before=None, after=None):
    c.execute('INSERT INTO site_ad_versions(ad_id,action,before_json,after_json,changed_by,created_at) VALUES(?,?,?,?,?,?)',
              (ad_id,action,json.dumps(site_ad_snapshot(before,c),ensure_ascii=False) if before else '',json.dumps(site_ad_snapshot(after,c),ensure_ascii=False) if after else '',safe(session.get('adminUsername') or 'admin',100),now()))

def parse_ad_datetime(value):
    """Convert a datetime-local control value (Africa/Nairobi) to UTC ISO."""
    value=safe(value,40)
    if not value:
        return ''
    try:
        parsed=datetime.fromisoformat(value)
    except ValueError:
        raise ValueError('Enter a valid advert start/end date and time.')
    # datetime-local has no offset; interpret it as Kenya time (UTC+3).
    if parsed.tzinfo is None:
        parsed=parsed.replace(tzinfo=timezone(timedelta(hours=3)))
    return parsed.astimezone(timezone.utc).isoformat(timespec='seconds')


def ad_datetime_input(value):
    value=safe(value,60)
    if not value:
        return ''
    try:
        parsed=datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed=parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone(timedelta(hours=3))).strftime('%Y-%m-%dT%H:%M')
    except ValueError:
        return ''
def now(): return datetime.now(timezone.utc).isoformat()
def safe(v,n=5000): return str(v or '').strip()[:n]
def slugify(v):
 import unicodedata
 v=''.join(ch for ch in unicodedata.normalize('NFKD',str(v or '')) if not unicodedata.combining(ch)).lower()
 return re.sub(r'-+','-',re.sub(r'[^a-z0-9]+','-',v)).strip('-')[:75]
def safe_coordinate(value, minimum, maximum):
 try: number=float(str(value).strip())
 except (TypeError,ValueError): return None
 return number if minimum <= number <= maximum else None
def public_image_url(path, origin=None):
 path=safe(path,1200)
 if not path: return ''
 if path.startswith(('https://','http://')): return path
 origin=(origin or current_site()).rstrip('/')
 return origin + ('/' if not path.startswith('/') else '') + path
def safe_url(v):
 v=safe(v,500)
 if not v:return ''
 if not v.startswith(('http://','https://')):v='https://'+v
 return v if urlparse(v).scheme in ('http','https') and urlparse(v).netloc else ''
def school_whatsapp_url(phone, school_name='the institution'):
 digits=re.sub(r'\D','',str(phone or ''))
 if digits.startswith('2540') and len(digits)==13:
  digits='254'+digits[4:]
 elif len(digits)==10 and digits.startswith('0'):
  digits='254'+digits[1:]
 elif len(digits)==9 and digits.startswith(('7','1')):
  digits='254'+digits
 elif digits.startswith('00'):
  digits=digits[2:]
 if not (10 <= len(digits) <= 15):return ''
 message=quote_plus(f'Hello {school_name}, I found your contact on Kenya Schools and would like to make an enquiry.')
 return f'https://wa.me/{digits}?text={message}'
def support_whatsapp_url(phone):
  digits=re.sub(r'\D','',str(phone or ''))
  if digits.startswith('2540') and len(digits)==13:
   digits='254'+digits[4:]
  elif len(digits)==10 and digits.startswith('0'):
   digits='254'+digits[1:]
  elif len(digits)==9 and digits.startswith(('7','1')):
   digits='254'+digits
  elif digits.startswith('00'):
   digits=digits[2:]
  if not (10 <= len(digits) <= 15):return ''
  message=quote_plus('Hello Kenya Schools team. I found your directory and would like assistance.')
  return f'https://wa.me/{digits}?text={message}'
def get_or_create_customer(name,phone,email=''):
 name=safe(name,160); phone=safe(phone,60); email=safe(email,160)
 if not name or not phone: raise ValueError('A contact name and phone number are required to create a customer account.')
 with conn() as c:
  row=c.execute('SELECT id FROM customer_accounts WHERE phone=?',(phone,)).fetchone()
  if row:
   c.execute('UPDATE customer_accounts SET full_name=?,email=? WHERE id=?',(name,email,row['id']))
   return row['id']
  cur=c.execute('INSERT INTO customer_accounts(full_name,email,phone,created_at) VALUES(?,?,?,?)',(name,email,phone,now()))
  return cur.lastrowid

def normalise_contact(value):
 digits=re.sub(r'\D','',str(value or ''))
 if len(digits)==12 and digits.startswith('254'):return digits[-9:]
 if len(digits)==10 and digits.startswith('0'):return digits[-9:]
 return digits

def current_referral_partner():
 raw=request.cookies.get('schools_referral','')
 if not raw:return None
 try: code=referral_serializer.loads(raw,max_age=30*24*60*60)
 except (BadSignature,SignatureExpired,ValueError,TypeError):return None
 with conn() as c:
  row=c.execute("SELECT id,full_name,phone,email,code,status FROM referral_partners WHERE code=? AND status='active'",(code,)).fetchone()
 return dict(row) if row else None

def referral_reward_summary(partner_id):
 with conn() as c:
  row=c.execute("SELECT COUNT(*) AS referrals, SUM(CASE WHEN status='converted' THEN 1 ELSE 0 END) AS converted FROM school_referrals WHERE referrer_id=?",(partner_id,)).fetchone()
  rewards=c.execute("SELECT COALESCE(SUM(amount_kes),0) AS total, COALESCE(SUM(CASE WHEN status IN ('pending_clearance','payable') THEN amount_kes ELSE 0 END),0) AS outstanding, COALESCE(SUM(CASE WHEN status='paid' THEN amount_kes ELSE 0 END),0) AS paid FROM referral_rewards r JOIN school_referrals sr ON sr.id=r.referral_id WHERE sr.referrer_id=?",(partner_id,)).fetchone()
 return {'referrals':row['referrals'] or 0,'converted':row['converted'] or 0,'total':rewards['total'] or 0,'outstanding':rewards['outstanding'] or 0,'paid':rewards['paid'] or 0}

def audit(action,typ='',rid=None,detail=''):
 with conn() as c:c.execute('INSERT INTO audit_events(action,record_type,record_id,detail,created_at) VALUES(?,?,?,?,?)',(action,typ,rid,safe(detail,1000),now()))
def log_error(err,route=''):
 try:
  with conn() as c:c.execute('INSERT INTO admin_errors(level,message,route,stack,created_at) VALUES(?,?,?,?,?)',('error',safe(err,1000),route,safe(repr(err),6000),now()))
 except Exception:pass
 app.logger.exception('Application error')
def format_date(v):
 try:return datetime.fromisoformat(v.replace('Z','+00:00')).strftime('%-d %b %Y')
 except:return ''
def join_nonempty(items,sep=', '):return sep.join(str(x) for x in items if x)
def filter_nonempty(items):return [x for x in items if x]
COUNTIES=['Baringo','Bomet','Bungoma','Busia','Elgeyo-Marakwet','Embu','Garissa','Homa Bay','Isiolo','Kajiado','Kakamega','Kericho','Kiambu','Kilifi','Kirinyaga','Kisii','Kisumu','Kitui','Kwale','Laikipia','Lamu','Machakos','Makueni','Mandera','Marsabit','Meru','Migori','Mombasa','Murang’a','Nairobi','Nakuru','Nandi','Narok','Nyamira','Nyandarua','Nyeri','Samburu','Siaya','Taita-Taveta','Tana River','Tharaka-Nithi','Trans Nzoia','Turkana','Uasin Gishu','Vihiga','Wajir','West Pokot']

# Approximate county-seat reference positions for map discovery. These markers show a
# county's general reference town only; they are NOT school locations or verified campus pins.
COUNTY_MAP_REFERENCES={
 'Baringo':('Kabarnet',-0.4911,35.7434),'Bomet':('Bomet',-0.7813,35.3416),
 'Bungoma':('Bungoma',0.5635,34.5606),'Busia':('Busia',0.4608,34.1115),
 'Elgeyo-Marakwet':('Iten',0.6703,35.5081),'Embu':('Embu',-0.5389,37.4596),
 'Garissa':('Garissa',-0.4532,39.6461),'Homa Bay':('Homa Bay',-0.5273,34.4571),
 'Isiolo':('Isiolo',0.3546,37.5822),'Kajiado':('Kajiado',-1.8524,36.7768),
 'Kakamega':('Kakamega',0.2827,34.7519),'Kericho':('Kericho',-0.3676,35.2831),
 'Kiambu':('Kiambu',-1.1714,36.8356),'Kilifi':('Kilifi',-3.6305,39.8499),
 'Kirinyaga':('Kerugoya',-0.4989,37.2803),'Kisii':('Kisii',-0.6817,34.7667),
 'Kisumu':('Kisumu',-0.0917,34.7680),'Kitui':('Kitui',-1.3667,38.0106),
 'Kwale':('Kwale',-4.1737,39.4521),'Laikipia':('Rumuruti',0.2642,36.5385),
 'Lamu':('Lamu',-2.2717,40.9020),'Machakos':('Machakos',-1.5177,37.2634),
 'Makueni':('Wote',-1.7808,37.6288),'Mandera':('Mandera',3.9366,41.8670),
 'Marsabit':('Marsabit',2.3347,37.9899),'Meru':('Meru',0.0463,37.6559),
 'Migori':('Migori',-1.0634,34.4731),'Mombasa':('Mombasa',-4.0435,39.6682),
 'Murang’a':('Murang’a',-0.7210,37.1526),'Nairobi':('Nairobi',-1.2864,36.8172),
 'Nakuru':('Nakuru',-0.3031,36.0800),'Nandi':('Kapsabet',0.2039,35.1050),
 'Narok':('Narok',-1.0783,35.8601),'Nyamira':('Nyamira',-0.5633,34.9358),
 'Nyandarua':('Ol Kalou',-0.2700,36.3798),'Nyeri':('Nyeri',-0.4167,36.9500),
 'Samburu':('Maralal',1.0960,36.6980),'Siaya':('Siaya',0.0607,34.2881),
 'Taita-Taveta':('Mwatate',-3.5050,38.3770),'Tana River':('Hola',-1.4820,40.0334),
 'Tharaka-Nithi':('Kathwana',-0.3104,37.7700),'Trans Nzoia':('Kitale',1.0157,35.0062),
 'Turkana':('Lodwar',3.1190,35.5973),'Uasin Gishu':('Eldoret',0.5143,35.2698),
 'Vihiga':('Mbale',0.0810,34.7239),'Wajir':('Wajir',1.7471,40.0573),
 'West Pokot':('Kapenguria',1.2389,35.1110)
}

# Institution-specific photographs with source and reuse metadata.
# Only records with the matching institution slug are eligible; no institution is added or recategorised.
CC_BY_SA='https://creativecommons.org/licenses/by-sa/4.0/'
def commons_file(filename):
 from urllib.parse import quote
 return 'https://commons.wikimedia.org/wiki/Special:FilePath/'+quote(filename,safe='')+'?width=1280'
PHOTO_ASSETS={
 'alliance-high-school':[
  {'url':'https://upload.wikimedia.org/wikipedia/commons/thumb/8/8f/New_Complex_at_Alliance_High_School.jpg/1280px-New_Complex_at_Alliance_High_School.jpg','title':'New Complex at Alliance High School','author':'Hansie453','source':'https://commons.wikimedia.org/wiki/File:New_Complex_at_Alliance_High_School.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA},
  {'url':'https://thumb.wikimedia.org/wikipedia/commons/thumb/0/0f/Alliance_High_School_Administration_Block_-_Back_View.jpg/1280px-Alliance_High_School_Administration_Block_-_Back_View.jpg','title':'Alliance High School Administration Block, rear view','author':'NevilleOmangi','source':'https://commons.wikimedia.org/wiki/File:Alliance_High_School_Administration_Block_-_Back_View.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA}
 ],
 'university-of-nairobi':[
  {'url':commons_file('University of Nairobi, 2025 (01).jpg'),'title':'University of Nairobi: Gandhi Wing and University Towers','author':'Bahnfrend','source':'https://commons.wikimedia.org/wiki/File:University_of_Nairobi,_2025_(01).jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA},
  {'url':'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f3/University_of_Nairobi_Entrance.jpg/1280px-University_of_Nairobi_Entrance.jpg','title':'University of Nairobi Entrance','author':'EstherWikipedian','source':'https://commons.wikimedia.org/wiki/File:University_of_Nairobi_Entrance.jpg'},
  {'url':'https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b6/University_of_Nairobi_Tower.jpg/1280px-University_of_Nairobi_Tower.jpg','title':'University of Nairobi Tower','author':'EstherWikipedian','source':'https://commons.wikimedia.org/wiki/File:University_of_Nairobi_Tower.jpg'},
  {'url':'https://thumb.wikimedia.org/wikipedia/commons/thumb/2/28/University_of_Nairobi_Mahatma_Gandhi_Memorial_Library.jpg/1280px-University_of_Nairobi_Mahatma_Gandhi_Memorial_Library.jpg','title':'University of Nairobi Mahatma Gandhi Memorial Library','author':'EstherWikipedian','source':'https://commons.wikimedia.org/wiki/File:University_of_Nairobi_Mahatma_Gandhi_Memorial_Library.jpg'},
  {'url':commons_file('University of Nairobi, Kenya.jpg'),'title':'University of Nairobi, outside view','author':'EstherWikipedian','source':'https://commons.wikimedia.org/wiki/File:University_of_Nairobi,_Kenya.jpg'}
 ],
 'kenyatta-university':[
  {'url':commons_file('Kenyatta University Library View from the Central Adminstration Complex.jpg'),'title':'Kenyatta University Library and Central Administration Complex','author':'Endesia94','source':'https://commons.wikimedia.org/wiki/File:Kenyatta_University_Library_View_from_the_Central_Adminstration_Complex.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA},
  {'url':'https://upload.wikimedia.org/wikipedia/commons/thumb/e/e7/Kenyatta_University_Entrance.jpg/1280px-Kenyatta_University_Entrance.jpg','title':'Kenyatta University Entrance','author':'Thorkild Tylleskar','source':'https://commons.wikimedia.org/wiki/File:Kenyatta_University_Entrance.jpg'},
  {'url':'https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2f/KenyattaUnivAdmin.jpg/960px-KenyattaUnivAdmin.jpg','title':'Kenyatta University Central Administration Complex','author':'Thorkild Tylleskar','source':'https://commons.wikimedia.org/wiki/File:KenyattaUnivAdmin.jpg'},
  {'url':'https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2b/KenyattaUnivLibrary.jpg/960px-KenyattaUnivLibrary.jpg','title':'Kenyatta University Library','author':'Thorkild Tylleskar','source':'https://commons.wikimedia.org/wiki/File:KenyattaUnivLibrary.jpg'},
  {'url':'https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7f/KenyattaUnivCampanile.jpg/960px-KenyattaUnivCampanile.jpg','title':'Kenyatta University Campanile','author':'Thorkild Tylleskar','source':'https://commons.wikimedia.org/wiki/File:KenyattaUnivCampanile.jpg'},
  {'url':commons_file('KenyattaUnivComputerCentre.jpg'),'title':'Kenyatta University Computer Centre','author':'Thorkild Tylleskar','source':'https://commons.wikimedia.org/wiki/File:KenyattaUnivComputerCentre.jpg'}
 ],
 'strathmore-university':[
  {'url':commons_file('Strathmore-University-Management-science-building.jpg'),'title':'Strathmore University Management Science Building','author':'Strathmore University Kenya','source':'https://commons.wikimedia.org/wiki/File:Strathmore-University-Management-science-building.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA},
  {'url':commons_file('Strathmore University Student Centre.jpg'),'title':'Strathmore University Student Centre','author':'Strathmore University Kenya','source':'https://commons.wikimedia.org/wiki/File:Strathmore_University_Student_Centre.jpg'},
  {'url':commons_file('Strathmore University Library by night.jpg'),'title':'Strathmore University Library','author':'Strathmore University Kenya','source':'https://commons.wikimedia.org/wiki/File:Strathmore_University_Library_by_night.jpg'},
  {'url':commons_file('Strathmore-University.jpg'),'title':'Strathmore University students walking to class','author':'Strathmore University Kenya','source':'https://commons.wikimedia.org/wiki/File:Strathmore-University.jpg'}
 ],
 'mangu-high-school':[
  {'url':commons_file("Mang'u High School.png"),'title':"Mang'u High School administration block",'author':'Anthony Mudhoka','source':"https://commons.wikimedia.org/wiki/File:Mang%27u_High_School.png",'license':'CC BY-SA 4.0','license_url':'https://creativecommons.org/licenses/by-sa/4.0/'}
 ],
 'kenya-high-school':[
  {'url':'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cb/The_Kenya_High_School_Main_Gate.jpg/1280px-The_Kenya_High_School_Main_Gate.jpg','title':'The Kenya High School Main Gate','author':'Lilly Stein','source':'https://commons.wikimedia.org/wiki/File:The_Kenya_High_School_Main_Gate.jpg'}
 ],
 'kenya-medical-training-college-karen':[
  {'url':commons_file('Kenya Medical Training College Karen Campus entrance.jpg'),'title':'Kenya Medical Training College Karen Campus entrance','author':'Sdkb','source':'https://commons.wikimedia.org/wiki/File:Kenya_Medical_Training_College_Karen_Campus_entrance.jpg'}
 ],
 'jomo-kenyatta-university-of-agriculture-and-technology':[
  {'url':commons_file('New Science Complex Building JKUAT.JPG'),'title':'JKUAT Main Campus — New Science Complex','author':'Stephenwanjau','source':'https://commons.wikimedia.org/wiki/File:New_Science_Complex_Building_JKUAT.JPG','license':'CC BY-SA 3.0','license_url':'https://creativecommons.org/licenses/by-sa/3.0/'},
  {'url':commons_file('JKUAT-Main-Campus-Gate-A.jpg'),'title':'JKUAT Main Campus Gate A','author':'Onsomu','source':'https://commons.wikimedia.org/wiki/File:JKUAT-Main-Campus-Gate-A.jpg'}
 ],
 'alupe-university':[
  {'url':commons_file('Alupe University Administration Block.jpg'),'title':'Alupe University Administration Block','author':'Totibine','source':'https://commons.wikimedia.org/wiki/File:Alupe_University_Administration_Block.jpg'}
 ],
 'maseno-school':[
  {'url':commons_file('Maseno School Photo.jpg'),'title':'Maseno School group photograph beside the dining hall','author':'Ajwoga','source':'https://commons.wikimedia.org/wiki/File:Maseno_School_Photo.jpg','license':'CC BY-SA 3.0','license_url':'https://creativecommons.org/licenses/by-sa/3.0/'}
 ],
 'mount-kenya-university':[
  {'url':commons_file('CT MKU.png'),'title':'Mount Kenya University Thika Main Campus','author':'Jwkoigi','source':'https://commons.wikimedia.org/wiki/File:CT_MKU.png','license':'CC BY-SA 4.0','license_url':CC_BY_SA}
 ],
 'pwani-university':[
  {'url':commons_file('Pwani University Gate signage.jpg'),'title':'Pwani University main gate','author':'Queen Asali','source':'https://commons.wikimedia.org/wiki/File:Pwani_University_Gate_signage.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA}
 ],
 'brookhouse-school':[
  {'url':commons_file('Brook House School.jpg'),'title':'Brookhouse School entrance, Nairobi','author':'safaritravelplus','source':'https://commons.wikimedia.org/wiki/File:Brook_House_School.jpg','license':'CC0 1.0','license_url':'https://creativecommons.org/publicdomain/zero/1.0/'}
 ],
 # No image is assigned to SPU Limuru yet: the accessible official-campus photograph
 # found during this release has no stated reuse licence. Do not substitute its
 # Nairobi Church House campus or an unrelated Limuru building.
 'st-pauls-university':[],
 'kenya-utalii-college':[
  {'url':commons_file('Utalii Hotel.jpg'),'title':'Utalii Hotel — Kenya Utalii College training hotel','author':'Stephen wanjau','source':'https://commons.wikimedia.org/wiki/File:Utalii_Hotel.jpg','license':'CC BY-SA 3.0','license_url':'https://creativecommons.org/licenses/by-sa/3.0/'}
 ],
 'machakos-university':[
  {'url':commons_file('Machakos University gate.jpg'),'title':'Machakos University main gate','author':'Giovanni Cerretani','source':'https://commons.wikimedia.org/wiki/File:Machakos_University_gate.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA}
 ],
 'kca-university':[
  {'url':commons_file('KCA University.jpg'),'title':'KCA University main campus, Ruaraka','author':'Eddie Ogyner','source':'https://commons.wikimedia.org/wiki/File:KCA_University.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA}
 ],
 'aga-khan-academy-mombasa':[
  {'url':commons_file('Aga Khan Academy, Mombasa.JPG'),'title':'Aga Khan Academy Mombasa campus','author':'Danish Dhamani','source':'https://commons.wikimedia.org/wiki/File:Aga_Khan_Academy,_Mombasa.JPG','license':'CC BY-SA 3.0','license_url':'https://creativecommons.org/licenses/by-sa/3.0/'}
 ],
 'technical-university-of-kenya':[
  {'url':commons_file('The Technical University of Kenya.jpg'),'title':'Technical University of Kenya landmark building','author':'Harryamwayi','source':'https://commons.wikimedia.org/wiki/File:The_Technical_University_of_Kenya.jpg','license':'CC BY-SA 4.0','license_url':CC_BY_SA}
 ]
}
HERO_PHOTO=PHOTO_ASSETS['university-of-nairobi'][0]
PHOTO_CREDITS={item['url']:item for group in PHOTO_ASSETS.values() for item in group}
# Migrate only exact URLs previously assigned by this app as default images.
# User-uploaded and owner-selected media is never replaced by these rules.
RELEASE14_DEFAULT_PHOTO_REPLACEMENTS = {
 commons_file('Mount Kenya University, Nakuru.jpg'): commons_file('CT MKU.png'),
 commons_file('Pwani University grounds.jpg'): commons_file('Pwani University Gate signage.jpg'),
 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f3/University_of_Nairobi_Entrance.jpg/1280px-University_of_Nairobi_Entrance.jpg': commons_file('University of Nairobi, 2025 (01).jpg'),
 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/e7/Kenyatta_University_Entrance.jpg/1280px-Kenyatta_University_Entrance.jpg': commons_file('Kenyatta University Library View from the Central Adminstration Complex.jpg'),
 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/e1/Mang%27u_High_School.png/500px-Mang%27u_High_School.png': commons_file("Mang'u High School.png"),
 'https://upload.wikimedia.org/wikipedia/commons/1/17/Mang%27uhigh.jpg': commons_file("Mang'u High School.png"),
 commons_file("Mang'uhigh.jpg"): commons_file("Mang'u High School.png"),
 commons_file('JKUAT-Main-Campus-Gate-A.jpg'): commons_file('New Science Complex Building JKUAT.JPG'),
 # This former default showed SPU's Nairobi Church House site, not the Limuru main campus.
 # Retire that incorrect default instead of implying it is the Limuru campus.
 commons_file('Church house.jpg'): '',
}
def apply_real_photo_defaults():
 # Remove the retired generic hero, preserve owner media, and migrate only exact
 # historical default URLs listed above. Empty mapping values retire a wrong default.
 with conn() as c:
  rows=c.execute('SELECT id,slug,cover_path,photos_json FROM schools').fetchall()
  for row in rows:
   old_cover=(row['cover_path'] or '').strip()
   cover=RELEASE14_DEFAULT_PHOTO_REPLACEMENTS.get(old_cover,old_cover)
   raw=(row['photos_json'] or '').strip()
   try:
    gallery=json.loads(raw) if raw else []
    if not isinstance(gallery,list): gallery=[]
   except Exception:
    gallery=[]
   cleaned_gallery=[]
   for item in gallery:
    if not isinstance(item,str) or not item.strip():
     continue
    item=item.strip()
    if item=='/images/school-hero.webp' or item.endswith('/school-hero.webp'):
     continue
    item=RELEASE14_DEFAULT_PHOTO_REPLACEMENTS.get(item,item)
    if not item:
     continue
    if item not in cleaned_gallery:
     cleaned_gallery.append(item)
   cover_is_placeholder=(not cover or cover=='/images/school-hero.webp' or cover.endswith('/school-hero.webp'))
   assets=PHOTO_ASSETS.get(row['slug'],[])
   if cover_is_placeholder:
    cover=cleaned_gallery[0] if cleaned_gallery else (assets[0]['url'] if assets else '')
   # Keep the historical behaviour of adding a default gallery only when there
   # is no gallery at all. Never append to or replace an existing user gallery.
   if not cleaned_gallery and assets:
    cleaned_gallery=[item['url'] for item in assets]
   new_gallery=json.dumps(cleaned_gallery,ensure_ascii=False)
   if cover!=(row['cover_path'] or '').strip() or new_gallery!=(raw or '[]'):
    c.execute('UPDATE schools SET cover_path=?,photos_json=? WHERE id=?',(cover,new_gallery,row['id']))

def photo_attribution(url):
 item=PHOTO_CREDITS.get(str(url or '').strip())
 if not item:return None
 result=dict(item)
 result['licenseLabel']=item.get('license','CC BY-SA 4.0')
 result['licenseUrl']=item.get('license_url',CC_BY_SA)
 return result
def institution_initials(name):
 words=[x for x in re.split(r'\s+',str(name or '').strip()) if x]
 if not words:return 'SC'
 return ''.join(word[0] for word in words[:2]).upper()
app.jinja_env.globals.update(formatDate=format_date,join_nonempty=join_nonempty,filter_nonempty=filter_nonempty,phone_digits=lambda value: re.sub(r'[^0-9]','',str(value or '')),current_year=datetime.now().year,photoAttribution=photo_attribution,institutionInitials=institution_initials)
SEED=[('Alliance High School','alliance-high-school','school','Public','Secondary','Kiambu','Kikuyu','Boarding','Boys','Secondary education','https://www.alliancehighschool.ac.ke/','A recognised Kenyan secondary school in Kikuyu, Kiambu County. This directory profile is an introductory listing; contact the school directly for current admissions, fees and requirements.'),('Strathmore School','strathmore-school','school','Private','Primary, Junior, Secondary','Nairobi','Lavington','Day','','Contact institution for current curriculum details','https://www.strathmore.ac.ke/','A private school located in Lavington, Nairobi. Explore its official website for current school-life, admissions and transfer information.'),('University of Nairobi','university-of-nairobi','university','Public','University','Nairobi','Nairobi','','Mixed','Degree and postgraduate programmes','https://www.uonbi.ac.ke/','A public university based in Nairobi with multiple campuses and academic programmes. Visit the official website for current courses, admissions and campus information.'),('Kenyatta University','kenyatta-university','university','Public','University','Nairobi','Kahawa','','Mixed','Degree and postgraduate programmes','https://www.ku.ac.ke/','A public university whose main campus is in Kahawa, Nairobi County. Visit the official university website for current programmes, admissions and campus details.'),('Kenya Utalii College','kenya-utalii-college','college','Public','College / TVET','Nairobi','Off Thika Road','','Mixed','Hospitality and tourism training','https://utalii.ac.ke/','A hospitality and tourism training institution with its main campus off Thika Road in Nairobi. Visit the official website for current programmes, admissions and campus information.')]
with conn() as c:
 if c.execute('SELECT COUNT(*) FROM schools').fetchone()[0]==0:
  for r in SEED:
   name,slug,cat,own,levels,county,town,accom,gender,curr,web,desc=r; t=now()
   c.execute("INSERT INTO schools(name,slug,category,ownership,levels,county,town,accommodation,gender,curriculum,website,description,trust_status,promotion_tier,status,source_note,is_seeded,posted_at,expires_at,last_renewed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'recognised','none','published',?,1,?,'',?,?,?)",(name,slug,cat,own,levels,county,town,accom,gender,curr,web,desc,'Recognised public-information listing. The institution has not yet claimed or confirmed this profile on SCHOOLS.',t,t,t,t))


# Additional institution records for the national showcase. Existing records are
# never overwritten; institution confirmation remains separate from listing status.
FEATURED_INSTITUTIONS = [
 ('Mang’u High School','mangu-high-school','school','Public','Secondary','Kiambu','Thika','Boarding','Boys','Secondary education','https://www.manguhigh.sc.ke/','A national boys’ boarding school in Thika, Kiambu County. Explore the institution profile and contact the school directly for current admissions and reporting information.'),
 ('Alliance High School','alliance-high-school','school','Public','Secondary','Kiambu','Kikuyu','Boarding','Boys','Secondary education','https://www.alliancehighschool.ac.ke/','A long-established national boys’ boarding school in Kikuyu, Kiambu County. Confirm current admissions and reporting information directly with the school.'),
 ('Kenyatta University','kenyatta-university','university','Public','University','Nairobi','Kahawa','','Mixed','Degree and postgraduate programmes','https://www.ku.ac.ke/','A public university with its main campus in Kahawa, Nairobi County. Confirm current programmes and admissions directly with the university.'),
 ('University of Nairobi','university-of-nairobi','university','Public','University','Nairobi','Nairobi','','Mixed','Degree and postgraduate programmes','https://www.uonbi.ac.ke/','A public university based in Nairobi with multiple campuses and academic programmes. Confirm current programmes and admissions directly with the university.'),
 ('Strathmore University','strathmore-university','university','Private','University','Nairobi','Madaraka','','Mixed','Degree and postgraduate programmes','https://strathmore.edu/','A private university in Nairobi. Explore its official website for current programmes, admissions and campus information.'),
 ('Kenya Medical Training College – Karen Campus','kenya-medical-training-college-karen','college','Public','College / TVET','Nairobi','Karen','','Mixed','Medical and health training','https://kmtc.ac.ke/','A Kenya Medical Training College campus in Karen, Nairobi. Confirm current courses and admissions directly with KMTC.'),
 ('Jomo Kenyatta University of Agriculture and Technology','jomo-kenyatta-university-of-agriculture-and-technology','university','Public','University','Kiambu','Juja','','Mixed','Agriculture, engineering, technology and applied sciences','https://www.jkuat.ac.ke/','A public university based in Juja, Kiambu County. Visit the official university website for programmes and admissions.'),
 ('Alupe University','alupe-university','university','Public','University','Busia','Busia','','Mixed','University programmes','https://au.ac.ke/','A public university in Busia County, with its main campus along the Busia–Malaba Road.'),
 ('Mount Kenya University','mount-kenya-university','university','Private','University','Kiambu','Thika','','Mixed','Degree, diploma and certificate programmes','https://mku.ac.ke/','A private university with its main campus in Thika, Kiambu County. Confirm current programmes and campus details with the university.'),
 ('Potterhouse School','potterhouse-school','school','Private','International school; Kindergarten to Key Stage 5','Nairobi','Runda / Kiambu Road','Day','Mixed','International school; British National Curriculum','https://potterhouseschool.ac.ke/','Potterhouse School operates junior and senior school campuses in Runda and off Kiambu Road, Nairobi.'),
 ('SABIS International School – Runda','sabis-international-school-runda','school','Private','International school','Nairobi','Runda','Day','Mixed','SABIS system; IGCSE, AS and A Levels, AP and SAT','https://sabisrunda.sabis.net/','An international school in Runda, Nairobi, and a member of the SABIS Network.'),
 ('Pwani University','pwani-university','university','Public','University','Kilifi','Kilifi','','Mixed','University programmes','https://pu.ac.ke/','A public university situated in Kilifi County, in the coastal town of Kilifi.'),
 ('Brookhouse School','brookhouse-school','school','Private','International school; Kindergarten, Primary, Secondary and Sixth Form','Nairobi','Karen and Runda','Day and boarding','Mixed','British National Curriculum; IGCSE; A-levels','https://www.brookhouse.ac.ke/','A private international school with campuses in Karen and Runda, Nairobi. Boarding is available at the Karen campus.'),
 ('St. Paul’s University','st-pauls-university','university','Private','University','Kiambu','Limuru','','Mixed','Undergraduate and postgraduate programmes','https://spu.ac.ke/','A private chartered university with its main campus in Limuru and additional campuses in Nairobi and Nakuru.'),
 ('Kenya Utalii College','kenya-utalii-college','college','Public','College / TVET','Nairobi','Off Thika Road','','Mixed','Hospitality and tourism training','https://utalii.ac.ke/','A public hospitality and tourism training college with its main campus off Thika Road in Nairobi.'),
 ('Machakos University','machakos-university','university','Public','University','Machakos','Machakos','','Mixed','University programmes','https://mksu.ac.ke/','A public university in Machakos County. This directory profile helps learners discover the campus and its available information.'),
 ('KCA University','kca-university','university','Private','University','Nairobi','Ruaraka','','Mixed','University programmes','https://www.kcau.ac.ke/','A private university with its main campus in Ruaraka, Nairobi County.'),
 ('Aga Khan Academy Mombasa','aga-khan-academy-mombasa','school','Private','International school','Mombasa','Mombasa','','Mixed','International education','https://www.agakhanacademies.org/mombasa','An international school campus in Mombasa County.'),
 ('Chuka University','chuka-university','university','Public','University','Tharaka-Nithi','Chuka','','Mixed','University programmes','https://www.chuka.ac.ke/','A public university based in Chuka, Tharaka-Nithi County.'),
 ('Technical University of Kenya','technical-university-of-kenya','university','Public','University','Nairobi','Nairobi CBD','','Mixed','Technical and applied university programmes','https://tukenya.ac.ke/','A public technical university in Nairobi’s central business district.')
]
# Expanded public university and TVET directory seed. Names and primary locations are
# drawn from the Universities Fund / CUE and Ministry of Education / TVET directories.
# These are directory entries, not a promise that every course or current intake is licensed.
FEATURED_INSTITUTIONS.extend([
 ('University of Nairobi','university-of-nairobi-main','university','Public','University','Nairobi','Nairobi','','Mixed','Degree and postgraduate programmes','https://www.uonbi.ac.ke/','Public chartered university. Confirm current programmes and admissions with the university.'),
 ('Moi University','moi-university','university','Public','University','Uasin Gishu','Eldoret','','Mixed','Degree and postgraduate programmes','https://www.mu.ac.ke/','Public chartered university. Confirm current programmes, campus and admissions details directly.'),
 ('Kenyatta University','kenyatta-university-main','university','Public','University','Nairobi','Kahawa','','Mixed','Degree and postgraduate programmes','https://www.ku.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Egerton University','egerton-university','university','Public','University','Nakuru','Njoro','','Mixed','Degree and postgraduate programmes','https://www.egerton.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Maseno University','maseno-university','university','Public','University','Kisumu','Maseno','','Mixed','Degree and postgraduate programmes','https://www.maseno.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Masinde Muliro University of Science and Technology','masinde-muliro-university','university','Public','University','Kakamega','Kakamega','','Mixed','Science, technology and other university programmes','https://www.mmust.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Dedan Kimathi University of Technology','dedan-kimathi-university','university','Public','University','Nyeri','Nyeri','','Mixed','Technology, engineering and applied programmes','https://www.dkut.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Kisii University','kisii-university','university','Public','University','Kisii','Kisii','','Mixed','Degree and postgraduate programmes','https://www.kisiiuniversity.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('University of Eldoret','university-of-eldoret','university','Public','University','Uasin Gishu','Eldoret','','Mixed','Degree and postgraduate programmes','https://www.uoeld.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Maasai Mara University','maasai-mara-university','university','Public','University','Narok','Narok','','Mixed','Degree and postgraduate programmes','https://www.mmarau.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Jaramogi Oginga Odinga University of Science and Technology','jooust','university','Public','University','Siaya','Bondo','','Mixed','Science, technology and applied programmes','https://www.jooust.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Laikipia University','laikipia-university','university','Public','University','Laikipia','Nyahururu','','Mixed','Degree and postgraduate programmes','https://www.laikipia.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Garissa University','garissa-university','university','Public','University','Garissa','Garissa','','Mixed','Degree and postgraduate programmes','https://www.gau.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Karatina University','karatina-university','university','Public','University','Nyeri','Karatina','','Mixed','Degree and postgraduate programmes','https://www.karu.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Kibabii University','kibabii-university','university','Public','University','Bungoma','Bungoma','','Mixed','Degree and postgraduate programmes','https://www.kibu.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Kirinyaga University','kirinyaga-university','university','Public','University','Kirinyaga','Kutus','','Mixed','Degree and postgraduate programmes','https://www.kyu.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Meru University of Science and Technology','meru-university-science-technology','university','Public','University','Meru','Meru','','Mixed','Science, technology and applied programmes','https://www.must.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Multimedia University of Kenya','multimedia-university','university','Public','University','Nairobi','Ongata Rongai','','Mixed','Media, technology and university programmes','https://www.mmu.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ("Murang’a University of Technology",'muranga-university-technology','university','Public','University','Murang’a','Murang’a','','Mixed','Technology and applied university programmes','https://www.mut.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Rongo University','rongo-university','university','Public','University','Migori','Rongo','','Mixed','Degree and postgraduate programmes','https://www.rongovarsity.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('South Eastern Kenya University','south-eastern-kenya-university','university','Public','University','Kitui','Kitui','','Mixed','Degree and postgraduate programmes','https://www.seku.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Taita Taveta University','taita-taveta-university','university','Public','University','Taita-Taveta','Voi','','Mixed','Science, engineering and university programmes','https://www.ttu.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Technical University of Mombasa','technical-university-mombasa','university','Public','University','Mombasa','Mombasa Island','','Mixed','Technical and applied university programmes','https://www.tum.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('University of Embu','university-of-embu','university','Public','University','Embu','Embu','','Mixed','Degree and postgraduate programmes','https://www.embuni.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('University of Kabianga','university-of-kabianga','university','Public','University','Kericho','Kabianga','','Mixed','Degree and postgraduate programmes','https://www.kabianga.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Co-operative University of Kenya','co-operative-university-kenya','university','Public','University','Nairobi','Karen','','Mixed','Co-operative, business and university programmes','https://www.cuk.ac.ke/','Public chartered university. Confirm current programmes and admissions directly.'),
 ('Kaimosi Friends University','kaimosi-friends-university','university','Public','University','Vihiga','Kaimosi','','Mixed','Degree and postgraduate programmes','https://www.kafu.ac.ke/','Public university. Confirm current programmes and admissions directly.'),
 ('Open University of Kenya','open-university-of-kenya','university','Public','University','Nairobi','Konza / online','','Mixed','Open and distance learning programmes','https://ouk.ac.ke/','Public specialised degree-awarding institution. Confirm current programmes and admissions directly.'),
 ('Bomet University College','bomet-university-college','university','Public','University College','Bomet','Bomet','','Mixed','University programmes','https://www.buc.ac.ke/','Public university college listed by the Universities Fund. Confirm current programme approvals and admissions.'),
 ('Alupe University College','alupe-university-college','university','Public','University College','Busia','Busia','','Mixed','University programmes','https://www.auc.ac.ke/','Public university college listed by the Universities Fund. Confirm current programme approvals and admissions.'),
 ('Tom Mboya University','tom-mboya-university','university','Public','University','Homa Bay','Homa Bay','','Mixed','University programmes','https://www.tmu.ac.ke/','Public university institution. Confirm current programme approvals and admissions.'),
 ('Tharaka University','tharaka-university','university','Public','University','Tharaka-Nithi','Marimanti','','Mixed','University programmes','https://tharaka.ac.ke/','University institution listed by the Universities Fund. Confirm current programme approvals and admissions.'),
 ('Kisumu National Polytechnic','kisumu-national-polytechnic','college','Public','College / TVET','Kisumu','Kisumu','','Mixed','Technical and vocational training','https://kisumupoly.ac.ke/','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kabete National Polytechnic','kabete-national-polytechnic','college','Public','College / TVET','Nairobi','Kabete','','Mixed','Technical and vocational training','https://kabetepoly.ac.ke/','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('The Nairobi National Polytechnic','nairobi-national-polytechnic','college','Public','College / TVET','Nairobi','Nairobi CBD','','Mixed','Technical and vocational training','https://nairobipoly.ac.ke/','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('The Eldoret National Polytechnic','eldoret-national-polytechnic','college','Public','College / TVET','Uasin Gishu','Eldoret','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('The Kenya Coast National Polytechnic','kenya-coast-national-polytechnic','college','Public','College / TVET','Mombasa','Mombasa','','Mixed','Technical and vocational training','https://kenyacoastpoly.ac.ke/','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kisii National Polytechnic','kisii-national-polytechnic','college','Public','College / TVET','Kisii','Kisii','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kitale National Polytechnic','kitale-national-polytechnic','college','Public','College / TVET','Trans Nzoia','Kitale','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Meru National Polytechnic','meru-national-polytechnic','college','Public','College / TVET','Meru','Meru','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('North Eastern National Polytechnic','north-eastern-national-polytechnic','college','Public','College / TVET','Garissa','Garissa','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Nyeri National Polytechnic','nyeri-national-polytechnic','college','Public','College / TVET','Nyeri','Nyeri','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Sigalagala National Polytechnic','sigalagala-national-polytechnic','college','Public','College / TVET','Kakamega','Sigalagala','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Nyandarua National Polytechnic','nyandarua-national-polytechnic','college','Public','College / TVET','Nyandarua','Ol Kalau','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Tseikuru National Polytechnic','tseikuru-national-polytechnic','college','Public','College / TVET','Kitui','Tseikuru','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kajiado National Polytechnic','kajiado-national-polytechnic','college','Public','College / TVET','Kajiado','Kajiado','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kaiboi National Polytechnic','kaiboi-national-polytechnic','college','Public','College / TVET','Nandi','Kaiboi','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Jeremiah Nyagah National Polytechnic','jeremiah-nyagah-national-polytechnic','college','Public','College / TVET','Embu','Embu','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Bungoma National Polytechnic','bungoma-national-polytechnic','college','Public','College / TVET','Bungoma','Bungoma','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Shamberere National Polytechnic','shamberere-national-polytechnic','college','Public','College / TVET','Kakamega','Shamberere','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kericho National Polytechnic','kericho-national-polytechnic','college','Public','College / TVET','Kericho','Kericho','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Baringo National Polytechnic','baringo-national-polytechnic','college','Public','College / TVET','Baringo','Kabarnet','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Rift Valley National Polytechnic','rift-valley-national-polytechnic','college','Public','College / TVET','Nakuru','Nakuru','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Kiambu National Polytechnic','kiambu-national-polytechnic','college','Public','College / TVET','Kiambu','Kiambu','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Taita Taveta National Polytechnic','taita-taveta-national-polytechnic','college','Public','College / TVET','Taita-Taveta','Voi','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Michuki National Polytechnic','michuki-national-polytechnic','college','Public','College / TVET','Murang’a','Kangema','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Mawego National Polytechnic','mawego-national-polytechnic','college','Public','College / TVET','Homa Bay','Mawego','','Mixed','Technical and vocational training','','National Polytechnic listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Bondo Technical Training Institute','bondo-technical-training-institute','college','Public','College / TVET','Siaya','Bondo','','Mixed','Technical and vocational training','','Technical training institute listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Njoro Technical Training Institute','njoro-technical-training-institute','college','Public','College / TVET','Nakuru','Njoro','','Mixed','Technical and vocational training','','Technical training institute listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Aldai Technical Training Institute','aldai-technical-training-institute','college','Public','College / TVET','Nandi','Aldai','','Mixed','Technical and vocational training','','Technical training institute listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Nkabune Technical Training Institute','nkabune-technical-training-institute','college','Public','College / TVET','Meru','Meru','','Mixed','Technical and vocational training','','Technical training institute listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
 ('Musakasa Technical Training Institute','musakasa-technical-training-institute','college','Public','College / TVET','Bungoma','Musakasa','','Mixed','Technical and vocational training','','Technical training institute listed by the Ministry of Education / TVET. Check the current TVETA register and course approval before enrolling.'),
])

def import_featured_institutions():
 timestamp=now(); added=0
 with conn() as c:
  for row in FEATURED_INSTITUTIONS:
   name,slug,category,ownership,levels,county,town,accommodation,gender,curriculum,website,description=row
   if c.execute('SELECT 1 FROM schools WHERE slug=? OR (lower(name)=lower(?) AND lower(county)=lower(?))',(slug,name,county)).fetchone():
    continue
   c.execute("""INSERT INTO schools(name,slug,category,ownership,levels,county,town,accommodation,gender,curriculum,website,description,trust_status,promotion_tier,status,source_note,is_seeded,posted_at,expires_at,last_renewed_at,created_at,updated_at)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'recognised','none','published',?,1,?,'','',?,?)""",
    (name,slug,category,ownership,levels,county,town,accommodation,gender,curriculum,website,description,
     'Introductory directory profile based on the institution website. The institution has not yet claimed or confirmed this profile on Kenya Schools.',timestamp,timestamp,timestamp))
   added+=1
 if added: app.logger.info('Added %s researched institution profiles without changing existing records.',added)
import_featured_institutions()
# Clarify source provenance for legacy seeded profiles from this public-directory import.
with conn() as _institution_conn:
 _institution_conn.execute("""UPDATE schools SET source_note=CASE
  WHEN category='university' THEN 'Listed in a public higher-education directory (Universities Fund / CUE). This is a directory listing, not an institution-claimed profile. Confirm current programme approval and admissions directly with the institution.'
  WHEN category='college' THEN 'Listed in Ministry of Education / TVET public institution sources. This is a directory listing, not an institution-claimed profile. Confirm current TVETA registration and course approval directly before enrolling.'
  ELSE source_note END
  WHERE is_seeded=1 AND COALESCE(source_note,'') LIKE 'Introductory directory profile based on the institution website.%'""")


# Additive Phase 1 national public senior-school directory import.
# The source list is an independently published 2026 C1 school list; entries are
# marked unverified until each institution claims or confirms its profile.
C1_SOURCE_NOTE = (
 "Directory data transcribed from CBC Teachers Online, '2026 C1 Senior Schools: "
 "Complete List of National Schools by County', published 29 September 2026. "
 "County and sub-county are reproduced from that published list. This listing "
 "has not been individually confirmed by the institution on SCHOOLS."
)
def import_public_senior_schools():
 source_file=BASE/'public_senior_schools_2026.csv'
 if not source_file.is_file():
  app.logger.warning('Public C1 school seed file missing; existing directory left unchanged.')
  return
 added=0
 with source_file.open('r',encoding='utf-8-sig',newline='') as handle:
  entries=list(csv.DictReader(handle))
 with conn() as c:
  for item in entries:
   name=safe(item.get('name'),180)
   county=safe(item.get('county'),80)
   subcounty=safe(item.get('subcounty'),100)
   gender=safe(item.get('gender'),20)
   if not name or county not in COUNTIES:
    continue
   slug=slugify(name)
   existing=c.execute('SELECT id FROM schools WHERE slug=? OR (lower(name)=lower(?) AND lower(county)=lower(?))',(slug,name,county)).fetchone()
   if existing:
    continue
   base_slug=slug
   suffix=slugify(county) or 'public'
   candidate=f'{base_slug}-{suffix}'[:75]
   counter=2
   while c.execute('SELECT 1 FROM schools WHERE slug=?',(candidate,)).fetchone():
    candidate=f'{base_slug}-{suffix}-{counter}'[:75]
    counter+=1
   slug=candidate if slug!=base_slug else base_slug
   timestamp=now()
   description=(
    f"Listed as a C1 senior secondary school in the 2026 county directory. "
    f"The published source places it in {subcounty}, {county} County. "
    "Confirm current admissions, programmes, boarding availability and requirements directly with the school."
   )
   c.execute("""INSERT INTO schools
    (name,slug,category,ownership,levels,county,town,gender,curriculum,senior_school_cluster,description,
     trust_status,promotion_tier,status,source_note,is_seeded,posted_at,expires_at,
     last_renewed_at,created_at,updated_at)
    VALUES(?,?,'school','Public','C1 Senior Secondary',?,?,?, 'CBC Senior School','C1',?,
     'unverified','none','published',?,1,?,'','',?,?)""",
    (name,slug,county,subcounty,gender,description,C1_SOURCE_NOTE,timestamp,timestamp,timestamp))
   added+=1
 if added:
  app.logger.info('Added %s sourced C1 public senior-school profiles; existing records were not overwritten.',added)

import_public_senior_schools()

apply_real_photo_defaults()

# These two SPU Limuru photographs were supplied directly by the Kenya Schools
# administrator. They are first-party project assets, not scraped or hotlinked.
SPU_LIMURU_GATE_PHOTO='/images/institutions/spu-limuru-main-gate.png'
SPU_LIMURU_BUILDING_PHOTO='/images/institutions/spu-limuru-campus-building.webp'
def apply_spu_supplied_photos():
 with conn() as c:
  row=c.execute("SELECT id,cover_path,photos_json,campus_name FROM schools WHERE slug='st-pauls-university' OR lower(name)='st. paul’s university' LIMIT 1").fetchone()
  if not row:return
  cover=(row['cover_path'] or '').strip()
  try: gallery=json.loads(row['photos_json'] or '[]')
  except Exception: gallery=[]
  if not isinstance(gallery,list):gallery=[]
  gallery=[item for item in gallery if isinstance(item,str) and item.strip() and 'church house.jpg' not in item.lower()]
  # Never replace an administrator/institution-uploaded cover. Fill the blank
  # SPU cover left by retiring the incorrect Nairobi Church House campus default.
  wrong_previous_campus='church house.jpg' in cover.lower() or 'church_house' in cover.lower()
  if not cover or wrong_previous_campus:
   cover=SPU_LIMURU_GATE_PHOTO
  for photo in (SPU_LIMURU_GATE_PHOTO,SPU_LIMURU_BUILDING_PHOTO):
   if photo not in gallery:gallery.append(photo)
  campus_name=(row['campus_name'] or '').strip() or 'Limuru Main Campus'
  c.execute('UPDATE schools SET cover_path=?,photos_json=?,campus_name=?,updated_at=? WHERE id=?',(cover,json.dumps(gallery),campus_name,datetime.now(timezone.utc).isoformat(),row['id']))
apply_spu_supplied_photos()


def active_schools(where='',params=()):
 t=now()
 with conn() as c:return [dict(x) for x in c.execute(f"SELECT *, CASE WHEN promotion_tier <> 'none' AND promotion_expires_at > ? THEN promotion_tier ELSE 'none' END AS active_promotion_tier, COALESCE((SELECT ROUND(AVG(r.rating),1) FROM institution_reviews r WHERE r.school_id=schools.id AND r.status='approved'),0) AS average_rating, (SELECT COUNT(*) FROM institution_reviews r WHERE r.school_id=schools.id AND r.status='approved') AS review_count FROM schools WHERE status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) {where} ORDER BY CASE WHEN manual_featured_rank>0 THEN 0 ELSE 1 END, CASE WHEN manual_featured_rank>0 THEN manual_featured_rank ELSE 999999 END, CASE WHEN promotion_tier='vvip' AND promotion_expires_at>? THEN 0 WHEN promotion_tier='vip' AND promotion_expires_at>? THEN 1 ELSE 2 END, CASE WHEN cover_path IS NOT NULL AND TRIM(cover_path)<>'' THEN 0 ELSE 1 END, COALESCE(last_featured_at,'') ASC, name COLLATE NOCASE ASC",(t,t,*params,t,t)).fetchall()]
def feature_rotation(rows,limit=4):
 picked=rows[:limit]; stamp=datetime.now(timezone.utc)
 with conn() as c:
  for i,row in enumerate(picked):
   if row.get('active_promotion_tier',row.get('promotion_tier'))!='none':c.execute('UPDATE schools SET last_featured_at=? WHERE id=?',((stamp+timedelta(seconds=len(picked)-i)).isoformat(),row['id']))
 return picked
def base_context():
 t=now(); path=request.path
 promos=[]
 if not path.startswith('/admin') and path!='/':
  with conn() as c: rows=[dict(x) for x in c.execute("SELECT * FROM schools WHERE status='published' AND promotion_tier='vvip' AND promotion_expires_at>? AND (expires_at='' OR expires_at IS NULL OR expires_at>?) ORDER BY COALESCE(last_featured_at,'') ASC LIMIT 8",(t,t)).fetchall()]
  promos=feature_rotation(rows,3)
 with conn() as c: public_settings={r['key']:r['value'] for r in c.execute("SELECT key,value FROM site_settings WHERE key IN ('business_name','contact_email','contact_phone','whatsapp','payment_instructions','mpesa_paybill','mpesa_till','mpesa_account','public_address','screen_recorder_enabled')")}
 screen_recorder_value=str(public_settings.pop('screen_recorder_enabled','0') or '0').strip().lower()
 screen_recorder_enabled=screen_recorder_value in ('1','true','yes','on','enabled')
 if not public_settings.get('contact_email'):public_settings['contact_email']='tororinnovations@gmail.com'
 site=current_site(); qrurl=site+'/?source=toror-signature-qr'
 qr=qrcode.QRCode(box_size=3,border=1); qr.add_data(qrurl); qr.make(fit=True); im=qr.make_image(fill_color='#17324d',back_color='white'); bio=BytesIO(); im.save(bio,format='PNG')
 from base64 import b64encode
 return dict(current_year=datetime.now().year,publicSettings=public_settings,supportWhatsappUrl=support_whatsapp_url(public_settings.get('whatsapp')),siteName='Kenya Schools',siteUrl=site,companyName='Toror Technology and Innovations Limited',qrData='data:image/png;base64,'+b64encode(bio.getvalue()).decode(),metaTitle='Kenyan Schools Directory | Find Schools Across Kenya',metaDescription='Find schools in Kenya by name, county and level. Explore nursery, primary, junior, secondary, boarding and private schools, plus colleges, TVET institutions and universities.',canonical=site+('/' if path=='/' else path),pageImage=site+'/images/kenya-schools-profile.jpg',pageImageAlt='Kenya Schools education directory',heroCredit=photo_attribution(HERO_PHOTO['url']),isAdmin=bool(session.get('admin')),screenRecorderEnabled=screen_recorder_enabled,csrfToken=session.get('csrfToken',''),robots='index,follow',globalPromos=promos,structured_data={'@context':'https://schema.org','@type':'WebSite','name':'Kenya Schools','alternateName':'kenyanschools.co.ke','url':site,'description':'Find schools in Kenya by name, county and education level. Explore school, college, TVET and university profiles.','publisher':{'@type':'Organization','name':'Kenya Schools','url':site,'logo':{'@type':'ImageObject','url':site+'/images/schools-icon-512.png'}},'potentialAction':{'@type':'SearchAction','target':site+'/schools?q={search_term_string}','query-input':'required name=search_term_string'}})
def page(template,**kwargs):
 ctx=base_context(); ctx.update(kwargs)
 if template=='directory':
  with conn() as c:
   ctx.setdefault('clusterOptions',[r['senior_school_cluster'] for r in c.execute("SELECT DISTINCT senior_school_cluster FROM schools WHERE status='published' AND COALESCE(senior_school_cluster,'')<>'' ORDER BY senior_school_cluster").fetchall()])
  ctx.setdefault('metaTitle', (kwargs.get('title') or 'Explore institutions')+' | Kenya Schools')
  ctx.setdefault('metaDescription', (kwargs.get('intro') or 'Explore schools, colleges and universities across Kenya.')+' Compare institution profiles, locations, programmes and contact information.')
  ctx.setdefault('canonical', current_site()+request.path)
  if request.args: ctx['robots']='noindex,follow'
  if len(kwargs.get('schools',[]))<3: ctx['robots']='noindex,follow'
  directory_rows=kwargs.get('schools',[]) or []
  directory_url=ctx.get('canonical',current_site()+request.path)
  list_items=[{'@type':'ListItem','position':i+1,'name':row.get('name','Institution'),'url':current_site()+'/school/'+row.get('slug','')} for i,row in enumerate(directory_rows[:100]) if row.get('slug')]
  ctx['structured_data']={'@context':'https://schema.org','@graph':[
   {'@type':'CollectionPage','@id':directory_url+'#collection','name':ctx.get('metaTitle'),'description':ctx.get('metaDescription'),'url':directory_url,'numberOfItems':len(directory_rows),'mainEntity':{'@type':'ItemList','numberOfItems':len(directory_rows),'itemListElement':list_items}},
   {'@type':'BreadcrumbList','itemListElement':[{'@type':'ListItem','position':1,'name':'Home','item':current_site()+'/'},{'@type':'ListItem','position':2,'name':'Schools directory','item':current_site()+'/schools'},{'@type':'ListItem','position':3,'name':ctx.get('title') or 'Institutions','item':directory_url}]}
  ]}
 elif template=='home':
  ctx.update(metaTitle='Kenyan Schools Directory | Find Schools in Kenya | Kenyanschools.co.ke',
   metaDescription='Discover Kenyan schools, international schools, colleges, TVET institutions and universities. Explore campus photos, county locations, programmes and admissions information.')
 elif template=='contact':
  ctx.update(metaTitle='Contact Kenya Schools',metaDescription='Contact the Kenya Schools team about institution listings, education information, school portals and campus accommodation.')
 elif template=='advertise':
  ctx.update(metaTitle='List Your Institution | Kenya Schools',metaDescription='Create a school listing, showcase your campus, publish admissions information and reach parents and learners searching for institutions in Kenya.')
 elif template=='portal':
  ctx.update(metaTitle='Get a School Website & Portal | Kenya Schools',metaDescription='Get a modern school website with admissions pages, galleries, announcements and an easy content dashboard.')
 elif template=='campus':
  ctx.update(metaTitle='Student Accommodation, Hostels & Rentals in Kenya | Kenya Schools',metaDescription='Explore student hostels, rental accommodation and campus-area services. Find places near colleges and universities.')
 elif template=='opportunities-abroad':
  ctx.update(metaTitle='Study Abroad for Kenyans | Scholarships & Overseas Work | Kenya Schools',
   metaDescription='Study abroad from Kenya, scholarships and overseas work information. Explore Canada, the UK, USA, Australia and Europe, compare requirements and register interest.',
   pageImage=current_site()+'/images/kenya-schools-profile.jpg',
   pageImageAlt='Kenya Schools — study abroad, scholarship and overseas opportunity information for Kenyans')
  hub_url=current_site()+'/opportunities-abroad'
  destination_items=[{'@type':'ListItem','position':i+1,'name':d['name'],'url':hub_url+'/'+d['slug']} for i,d in enumerate(GLOBAL_DESTINATIONS)]
  faq_items=[
   {'@type':'Question','name':'Can Kenya Schools guarantee admission, a scholarship, a job or a visa?','acceptedAnswer':{'@type':'Answer','text':'No. Kenya Schools provides destination information and a supervised interest and opportunity discovery service. Admissions, funding, employment and visa decisions are made by the relevant institutions, employers and authorities.'}},
   {'@type':'Question','name':'Are all overseas study and work opportunities already verified and available?','acceptedAnswer':{'@type':'Answer','text':'No. Public opportunity listings appear after an administrator has checked the original source and verified the listing details. If no verified listing is available, you can register your interest for review.'}},
   {'@type':'Question','name':'Where should I confirm course requirements, costs and application deadlines?','acceptedAnswer':{'@type':'Answer','text':'Confirm current requirements, tuition and living costs, deadlines and application procedures directly with the official university, scholarship provider, employer or government authority.'}},
   {'@type':'Question','name':'Can Kenyan applicants register interest in study abroad or overseas work information?','acceptedAnswer':{'@type':'Answer','text':'Yes. Applicants can privately submit their study, scholarship or overseas-work interests for review. Submitting an interest profile is not an admission, job or visa application.'}}
  ]
  ctx['structured_data']={'@context':'https://schema.org','@graph':[
   {'@type':'CollectionPage','@id':hub_url+'#webpage','name':ctx['metaTitle'],'description':ctx['metaDescription'],'url':hub_url,'inLanguage':'en-KE','isPartOf':{'@type':'WebSite','@id':current_site()+'/#website'},'about':[{'@type':'Thing','name':'Study abroad for Kenyan students'},{'@type':'Thing','name':'Scholarships for Kenyan applicants'},{'@type':'Thing','name':'Overseas work information'}],'mainEntity':{'@type':'ItemList','name':'Study abroad destination guides','numberOfItems':len(destination_items),'itemListElement':destination_items}},
   {'@type':'BreadcrumbList','itemListElement':[{'@type':'ListItem','position':1,'name':'Home','item':current_site()+'/'},{'@type':'ListItem','position':2,'name':'Study and Work Abroad','item':hub_url}]},
   {'@type':'FAQPage','mainEntity':faq_items}
  ]}
 elif template=='global-country':
  ctx.setdefault('metaTitle', 'Study Opportunities in '+kwargs.get('destination',{}).get('name','your destination')+' | Global Opportunities')
  ctx.setdefault('metaDescription', 'Explore study and scholarship information for '+kwargs.get('destination',{}).get('name','international destinations')+'. Check official entry requirements and verified opportunity updates.')
 elif template=='global-listings':
  ctx.update(metaTitle='Verified Study, Scholarship & Global Opportunity Listings | Kenya Schools',metaDescription='Browse manually reviewed opportunity information and open official institution or employer application pages.')
 elif template=='global-offer':
  ctx.setdefault('metaTitle', kwargs.get('offer',{}).get('title','Global Opportunity')+' | Kenya Schools')
  ctx.setdefault('metaDescription', kwargs.get('offer',{}).get('summary','Review opportunity eligibility and official application details.'))
 return render_template(template+'.html',**ctx)
def error_page(title,message,status=400):return page('error',title=title,message=message),status
def admin_required():
 if not session.get('admin'):return redirect('/admin/login')
 return None
def csrf_ok():
 a=safe(request.form.get('_csrf')); b=safe(session.get('csrfToken'))
 return bool(a and b and hmac.compare_digest(a,b))
def admin_guard():
 r=admin_required()
 if r:return r
 if not csrf_ok():return error_page('Session check failed','Please reload the admin page and try again.',403)
 return None
def expire_listings():
 with conn() as c:c.execute("UPDATE schools SET status='expired',updated_at=? WHERE status='published' AND is_seeded=0 AND expires_at<>'' AND expires_at<?",(now(),now()))
expire_listings()

def create_backup():
 stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'); dest=BACKUP/f'schools-{stamp}.sqlite'
 with conn() as c:
  target=sqlite3.connect(dest); c.backup(target); target.close()
 for old in sorted(BACKUP.glob('*.sqlite'),reverse=True)[14:]:old.unlink(missing_ok=True)
 return dest

def maintenance_loop():
 import time
 time.sleep(5)
 try: create_backup()
 except Exception as exc: log_error(exc, 'startup-backup')
 last_backup=time.monotonic()
 while True:
  try: expire_listings()
  except Exception as exc: log_error(exc, 'scheduled-expiry')
  try:
   engine_tick=globals().get('global_automation_tick')
   if callable(engine_tick): engine_tick(force=False)
  except Exception as exc: log_error(exc, 'global-opportunities-engine')
  if time.monotonic()-last_backup >= 86400:
   try: create_backup(); last_backup=time.monotonic()
   except Exception as exc: log_error(exc, 'scheduled-backup')
  time.sleep(60)
threading.Thread(target=maintenance_loop,daemon=True,name='schools-maintenance').start()

@app.before_request
def enforce_canonical_origin():
 if not PROD or request.path == '/healthz':
  return
 canonical_host=urlparse(SITE).netloc.lower()
 if request.host.lower()!=canonical_host or not request.is_secure:
  target=SITE+request.path
  if request.query_string:
   target+='?'+request.query_string.decode('utf-8','replace')
  return redirect(target,code=301)

@app.before_request
def record_public_visit():
 path=request.path or '/'
 if path.startswith(('/admin','/static','/css','/js','/images','/uploads','/healthz','/pulse_receiver')) or path in ('/favicon.ico','/robots.txt','/sitemap.xml'):
  return
 # Optional analytics are off until a visitor opts in through Cookie settings.
 if request.cookies.get('schools_analytics') != '1':
  return
 if request.method != 'GET' or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
  return
 agent=safe(request.user_agent.string,300).lower()
 if any(token in agent for token in ('bot','crawler','spider','slurp','headless','uptime','monitoring')):
  return
 try:
  # Daily pseudonymous key; no IP address is stored.
  from hashlib import sha256
  raw=(request.cookies.get('schools_visit') or secrets.token_urlsafe(24))
  key=sha256(raw.encode()).hexdigest()
  with conn() as c:
   c.execute('INSERT INTO visitor_events(path,visitor_key,user_agent,referrer,created_at) VALUES(?,?,?,?,?)',
    (path[:300],key,safe(request.user_agent.string,300),safe(request.referrer,500),now()))
  request._visit_cookie=raw
 except Exception as exc:
  log_error(exc,'visitor-tracking')

@app.route('/pulse_receiver', methods=['GET','POST','OPTIONS'])
def pulse_receiver():
 # Compatibility endpoint for older installed PWA clients; telemetry must never block browsing.
 if request.method == 'OPTIONS':
  response=make_response('',204)
 else:
  response=make_response('',204)
 response.headers['Cache-Control']='no-store'
 return response

@app.after_request
def security_headers(resp):
 resp.headers.setdefault('X-Content-Type-Options','nosniff'); resp.headers.setdefault('Referrer-Policy','strict-origin-when-cross-origin'); resp.headers.setdefault('X-Frame-Options','SAMEORIGIN'); resp.headers.setdefault('Permissions-Policy','camera=(), microphone=(), geolocation=()')
 if hasattr(request,'_visit_cookie'):
  resp.set_cookie('schools_visit',request._visit_cookie,max_age=31536000,httponly=True,samesite='Lax',secure=PROD)
 if request.cookies.get('schools_analytics') != '1' and request.cookies.get('schools_visit'):
  resp.delete_cookie('schools_visit',path='/')
 if request.path.startswith(('/admin','/track-portal','/conversation')):
  resp.headers['Cache-Control']='private, no-store, max-age=0'
  resp.headers['Pragma']='no-cache'
 if PROD:resp.headers.setdefault('Strict-Transport-Security','max-age=31536000; includeSubDomains')
 return resp
@app.get('/healthz')
def health():
 try:
  with conn() as c:c.execute('SELECT 1')
  return {'ok':True,'service':'kenya-schools-platform','release':APP_RELEASE,'time':now()}
 except Exception as e:return {'ok':False},503
@app.get('/')
def home():
 with conn() as c:
  counts={k:c.execute('SELECT COUNT(*) FROM schools WHERE status="published"'+(f' AND category="{cat}"' if cat else '')).fetchone()[0] for k,cat in [('allCount',''),('schoolCount','school'),('collegeCount','college'),('universityCount','university')]}
  county_rows=c.execute("SELECT county,COUNT(*) AS count FROM schools WHERE status='published' AND category='school' AND county<>'' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) GROUP BY county ORDER BY county COLLATE NOCASE",(now(),)).fetchall()
 countyDirectory=[{'name':r['county'],'count':r['count'],'slug':slugify(r['county'])} for r in county_rows]
 # The established institutions lead the same continuous card run; no separate image gallery.
 manual_featured=active_schools('AND manual_featured_rank>0')[:8]
 campus_priority=[
  'mangu-high-school',
  'alliance-high-school',
  'kenyatta-university',
  'university-of-nairobi',
  'st-pauls-university',
  'kenya-utalii-college',
  'strathmore-university',
  'jomo-kenyatta-university-of-agriculture-and-technology',
  'mount-kenya-university'
 ]
 photo_slugs=list(campus_priority)
 campus_placeholders=','.join(['?']*len(photo_slugs))
 campus_rows=active_schools(
  "AND manual_featured_rank=0 AND slug IN ("+campus_placeholders+") AND cover_path IS NOT NULL AND TRIM(cover_path)<>''",
  photo_slugs)
 campus_by_slug={x['slug']:x for x in campus_rows}
 photo_featured=[campus_by_slug[x] for x in campus_priority[:4] if x in campus_by_slug]
 photo_more=[]
 # SPU Limuru now has two administrator-supplied photographs and remains in this
 # continuous showcase after the four established lead institutions.
 if 'st-pauls-university' in campus_by_slug:
  photo_more.append(campus_by_slug['st-pauls-university'])
 photo_more.extend([campus_by_slug[x] for x in campus_priority[5:] if x in campus_by_slug])
 text_featured=active_schools("AND manual_featured_rank=0 AND (cover_path IS NULL OR TRIM(cover_path)='') AND slug NOT IN ('st-pauls-university','kenya-utalii-college','potterhouse-school','sabis-international-school-runda','mangu-high-school')")[:12]
 showcase_text=[]
 with conn() as c:
  for slug in ('kenya-utalii-college','potterhouse-school','sabis-international-school-runda'):
   row=c.execute("SELECT * FROM schools WHERE slug=? AND status='published'",(slug,)).fetchone()
   if row: showcase_text.append(dict(row))
 vvip=feature_rotation(active_schools("AND promotion_tier='vvip' AND promotion_expires_at>?",[now()]),3)
 return page('home',manual_featured=manual_featured,photo_featured=photo_featured,photo_more=photo_more,showcase_text=showcase_text,text_featured=text_featured,vvip=vvip,counts=counts,counties=COUNTIES,countyDirectory=countyDirectory,sideAds=active_side_ads())
@app.get('/schools')
def schools():
 fields={k:safe(request.args.get(k),n) for k,n in [('q',120),('county',80),('ownership',40),('level',60),('accommodation',40),('category',30),('gender',40),('town',80),('curriculum',100),('cluster',4)]}
 cond=[]; vals=[]; q=fields['q']
 if q:cond.append('(name LIKE ? OR description LIKE ? OR town LIKE ? OR county LIKE ? OR ownership LIKE ? OR levels LIKE ? OR accommodation LIKE ? OR curriculum LIKE ?)'); vals += [f'%{q}%']*8
 for k in ('county','ownership','category','gender'):
  if fields[k]:cond.append(k+'=?'); vals.append(fields[k])
 for k in ('level','accommodation','town','curriculum'):
  if fields[k]:cond.append(k+' LIKE ?'); vals.append('%'+fields[k]+'%')
 if fields['cluster'] in ('C1','C2','C3','C4'):
  cond.append('senior_school_cluster=?'); vals.append(fields['cluster'])
 results=active_schools(('AND '+' AND '.join(cond)) if cond else '',vals)
 ctx={'schools':results,'filters':fields,'title':'Explore institutions','intro':'Search schools, colleges and universities across Kenya.','counties':COUNTIES}
 out=page('directory',**ctx); return out
@app.get('/saved-schools')
def saved_schools_page():
 return page('saved-schools',metaTitle='Saved Schools | Kenya Schools',metaDescription='Return to the schools and institutions you have saved on this device.',robots='noindex,follow')

@app.get('/compare-schools')
def compare_schools_page():
 raw=safe(request.args.get('schools'),500)
 slugs=list(dict.fromkeys([slug for slug in raw.split(',') if re.fullmatch(r'[a-z0-9-]{1,100}',slug)]))[:3]
 records=[]
 if slugs:
  placeholders=','.join('?' for _ in slugs)
  found=active_schools(f'AND slug IN ({placeholders})',slugs)
  by_slug={item['slug']:item for item in found}
  records=[by_slug[slug] for slug in slugs if slug in by_slug]
 return page('compare-schools',compareSchools=records,metaTitle='Compare Schools | Kenya Schools',metaDescription='Compare published school and institution profile information side by side.',robots='noindex,follow')

@app.route('/suggest-institution',methods=['GET','POST'])
@limiter.limit('5 per hour',methods=['POST'])
def suggest_institution():
 if request.method=='GET':
  return page('suggest-institution',sent=request.args.get('sent')=='1',counties=COUNTIES,robots='noindex,follow',metaTitle='Suggest an Institution | Kenya Schools',metaDescription='Suggest a school, college, TVET or university for review by Kenya Schools.')
 if safe(request.form.get('website_confirm'),180):return redirect('/suggest-institution?sent=1')
 name=safe(request.form.get('institution_name'),180)
 category=safe(request.form.get('category'),30)
 county=safe(request.form.get('county'),80)
 ownership=safe(request.form.get('ownership'),40) or 'Unconfirmed'
 town=safe(request.form.get('town'),100)
 website=safe_url(request.form.get('website'))
 source_url=safe_url(request.form.get('source_url'))
 details=safe(request.form.get('details'),1200)
 submitter=safe(request.form.get('submitter_name'),120)
 email=safe(request.form.get('submitter_email'),160)
 if not name or category not in ('school','college','university') or county not in COUNTIES or not details:
  return error_page('Complete the institution details','Enter the institution name, type, county and a short explanation so our team can check the listing.')
 if website and not website.startswith('https://'):return error_page('Use a secure website address','Institution website links must begin with https://.')
 if source_url and not source_url.startswith('https://'):return error_page('Use a secure source link','Evidence links must begin with https://.')
 with conn() as c:
  duplicate=c.execute("SELECT id FROM schools WHERE lower(name)=lower(?) AND lower(county)=lower(?) UNION SELECT id FROM institution_suggestions WHERE lower(institution_name)=lower(?) AND lower(county)=lower(?) AND status IN ('pending','approved') LIMIT 1",(name,county,name,county)).fetchone()
  if duplicate:return error_page('This institution may already be listed','Search the directory first. If the current profile is incomplete, use the profile feedback or contact route instead.')
  c.execute('INSERT INTO institution_suggestions(institution_name,category,ownership,county,town,website,source_url,details,submitter_name,submitter_email,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(name,category,ownership,county,town,website,source_url,details,submitter,email,'pending',now()))
 audit('institution_suggestion_received','institution_suggestion',None,name+' · '+county)
 return redirect('/suggest-institution?sent=1')

@app.post('/admin/institution-suggestions/<int:suggestion_id>/review')
def admin_institution_suggestion_review(suggestion_id):
 r=admin_guard()
 if r:return r
 decision=safe(request.form.get('decision'),30)
 note=safe(request.form.get('admin_note'),1000)
 if decision not in ('approve','reject','needs_info'):return error_page('Choose a review decision','Select approve, reject or request more information.',400)
 with conn() as c:
  row=c.execute('SELECT * FROM institution_suggestions WHERE id=?',(suggestion_id,)).fetchone()
  if not row:abort(404)
  school_id=None
  if decision=='approve':
   existing=c.execute('SELECT id FROM schools WHERE lower(name)=lower(?) AND lower(county)=lower(?)',(row['institution_name'],row['county'])).fetchone()
   if existing:school_id=existing['id']
   else:
    base=slugify(row['institution_name']); slug=base; suffix=2
    while c.execute('SELECT 1 FROM schools WHERE slug=?',(slug,)).fetchone():slug=f'{base}-{suffix}';suffix+=1
    timestamp=now()
    source_note='Community-submitted institution profile, reviewed by Kenya Schools before publication. Profile has not been independently confirmed by the institution.'
    if row['source_url']:source_note+=' Submitted evidence: '+row['source_url']
    c.execute("""INSERT INTO schools(name,slug,category,ownership,levels,county,town,website,description,trust_status,promotion_tier,status,source_note,is_seeded,posted_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'unverified','none','published',?,0,?,?,?)""",(row['institution_name'],slug,row['category'],row['ownership'],('School' if row['category']=='school' else ('College / TVET' if row['category']=='college' else 'University')),row['county'],row['town'],row['website'],row['details'],source_note,timestamp,timestamp,timestamp))
    school_id=c.execute('SELECT id FROM schools WHERE slug=?',(slug,)).fetchone()['id']
   status='approved'
  else:status='rejected' if decision=='reject' else 'needs_info'
  c.execute('UPDATE institution_suggestions SET status=?,admin_note=?,reviewed_at=?,published_school_id=? WHERE id=?',(status,note,now(),school_id,suggestion_id))
 global_audit('institution_suggestion_reviewed','institution_suggestion',suggestion_id,decision)
 return redirect('/admin/institutions#institution-suggestions')

@app.get('/directory/<category>')
def directory(category):
 category=category if category in ('school','college','university') else 'school'; label={'school':'Schools','college':'Colleges & TVET institutions','university':'Universities'}[category]
 fields={'category':category,'q':'','county':safe(request.args.get('county'),80),'ownership':safe(request.args.get('ownership'),40),'level':safe(request.args.get('level'),60),'accommodation':safe(request.args.get('accommodation'),40),'gender':'','town':'','curriculum':''}
 cond=['AND category=?']; vals=[category]
 for k in ('ownership','county'):
  if fields[k]:cond.append('AND '+k+'=?'); vals.append(fields[k])
 for k in ('level','accommodation'):
  if fields[k]:cond.append('AND '+k+' LIKE ?'); vals.append('%'+fields[k]+'%')
 return page('directory',schools=active_schools(' '.join(cond),vals),filters=fields,title=f"{fields['ownership']+' ' if fields['ownership'] else ''}{label}{' in '+fields['county'] if fields['county'] else ''}",intro=f"Discover {label.lower()} and explore institution profiles across {fields['county'] or 'Kenya'}.",counties=COUNTIES)
@app.get('/international-schools-in-kenya')
def international_schools_directory():
 records=active_schools("AND category='school' AND (lower(levels) LIKE '%international%' OR lower(curriculum) LIKE '%international%' OR lower(name) LIKE '%international%')")
 return page('directory',schools=records,filters={'category':'school','q':'','county':'','ownership':'','level':'','accommodation':'','gender':'','town':'','curriculum':'international','cluster':''},title='International Schools in Kenya',intro='Explore international and internationally oriented schools in Kenya. Check each institution’s official profile for curriculum, admissions and campus details.',counties=COUNTIES,metaTitle='International Schools in Kenya | Kenya Schools',metaDescription='Explore international schools in Kenya by location, school profile, campus information and official admissions links.',canonical=current_site()+'/international-schools-in-kenya',robots='index,follow' if len(records)>=3 else 'noindex,follow')

@app.get('/<schoolKind>-schools-in-<county>')
def county_kind(schoolKind,county):
 if schoolKind not in ('private','public','boarding'):return error_page('Page not found','The requested education category was not found.',404)
 county=next((x for x in COUNTIES if slugify(x)==county),county.replace('-',' ').title()); cond=['AND category=?','AND lower(county)=lower(?)']; vals=['school',county]
 if schoolKind in ('private','public'):cond.append('AND ownership=?'); vals.append(schoolKind.title())
 else:cond.append('AND accommodation LIKE ?'); vals.append('%Boarding%')
 label={'private':'Private schools','public':'Public schools','boarding':'Boarding schools'}[schoolKind]
 f={'category':'school','q':'','county':county,'ownership':schoolKind.title() if schoolKind!='boarding' else '', 'level':'','accommodation':'Boarding' if schoolKind=='boarding' else '','gender':'','town':'','curriculum':''}
 return page('directory',schools=active_schools(' '.join(cond),vals),filters=f,title=f'{label} in {county}',intro=f'Explore {label.lower()} in {county}, Kenya.',counties=COUNTIES)
@app.get('/schools-in-<county>')
def county_all(county):
 county=next((x for x in COUNTIES if slugify(x)==county),county.replace('-',' ').title()); results=active_schools('AND lower(county)=lower(?) AND category=?',[county,'school']); f={'category':'','q':'','county':county,'ownership':'','level':'','accommodation':'','gender':'','town':'','curriculum':''}
 return page('directory',schools=results,filters=f,title=f'Schools in {county}, Kenya',intro=f'Explore published primary, junior and secondary school profiles in {county}, Kenya. Filter by ownership, education level, boarding and locality.',counties=COUNTIES)
@app.get('/shule-za-kenya')
def shule_za_kenya():
 results=active_schools("AND category='school'")
 fields={'category':'school','q':'','county':'','ownership':'','level':'','accommodation':'','gender':'','town':'','curriculum':''}
 return page('directory',schools=results,filters=fields,title='Shule za Kenya',intro='Tafuta shule nchini Kenya kwa jina, kaunti na kiwango cha masomo. Angalia taarifa za shule, eneo na mawasiliano yaliyowasilishwa. Thibitisha ada, udahili na nafasi moja kwa moja na shule.',counties=COUNTIES,metaTitle='Shule za Kenya | Orodha ya Shule Nchini Kenya',metaDescription='Tafuta shule za Kenya kwa kaunti, jina na kiwango cha masomo. Vinjari profaili za shule, maeneo, picha na mawasiliano yaliyowasilishwa.')

@app.get('/shule-za-<county>')
def shule_za_county(county):
 match=next((x for x in COUNTIES if slugify(x)==county),None)
 if not match: abort(404)
 results=active_schools("AND category='school' AND lower(county)=lower(?)",[match])
 fields={'category':'school','q':'','county':match,'ownership':'','level':'','accommodation':'','gender':'','town':'','curriculum':''}
 return page('directory',schools=results,filters=fields,title=f'Shule katika {match}',intro=f'Tafuta na vinjari shule zilizoorodheshwa katika Kaunti ya {match}, Kenya. Taarifa za ada, udahili na nafasi zinapaswa kuthibitishwa moja kwa moja na shule.',counties=COUNTIES,metaTitle=f'Shule katika {match}, Kenya | Kenya Schools',metaDescription=f'Orodha ya shule katika Kaunti ya {match}, Kenya. Tafuta profaili za shule, maeneo, picha na mawasiliano yaliyowasilishwa.')

@app.get('/map')
def school_map():
 county=safe(request.args.get('county'),80)
 category=safe(request.args.get('category'),30)
 query=safe(request.args.get('q'),120)
 filters=[]; filter_vals=[]
 if county: filters.append('lower(county)=lower(?)'); filter_vals.append(county)
 if category in ('school','college','university'): filters.append('category=?'); filter_vals.append(category)
 if query:
  filters.append('(name LIKE ? OR town LIKE ? OR county LIKE ?)')
  filter_vals.extend([f'%{query}%']*3)
 filter_sql=(' AND '+' AND '.join(filters)) if filters else ''
 pin_where='latitude IS NOT NULL AND longitude IS NOT NULL AND latitude BETWEEN -5.0 AND 5.5 AND longitude BETWEEN 33.5 AND 42.5'
 with conn() as c:
  total=c.execute(f"SELECT COUNT(*) FROM schools WHERE status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) AND {pin_where}{filter_sql}",(now(),*filter_vals)).fetchone()[0]
  rows=c.execute(f"SELECT id,name,slug,category,ownership,levels,county,town,latitude,longitude,trust_status FROM schools WHERE status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) AND {pin_where}{filter_sql} ORDER BY name COLLATE NOCASE LIMIT 2500",(now(),*filter_vals)).fetchall()
  county_rows=c.execute(f"SELECT county,COUNT(*) AS count FROM schools WHERE status='published' AND county<>'' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) {filter_sql} GROUP BY county ORDER BY county COLLATE NOCASE",(now(),*filter_vals)).fetchall()
 exact_points=[{'id':r['id'],'kind':'school','name':r['name'],'slug':r['slug'],'category':r['category'],'ownership':r['ownership'],'levels':r['levels'],'county':r['county'],'town':r['town'],'lat':r['latitude'],'lon':r['longitude'],'trust':r['trust_status']} for r in rows]
 county_points=[]
 for row in county_rows:
  reference=COUNTY_MAP_REFERENCES.get(row['county'])
  if not reference: continue
  town,lat,lon=reference
  county_slug=slugify(row['county'])
  if category in ('college','university'):
   county_href='/directory/'+category+'?county='+quote_plus(row['county'])
  elif category=='school':
   county_href='/schools-in-'+county_slug
  else:
   county_href='/schools?county='+quote_plus(row['county'])
  county_points.append({'id':'county-'+county_slug,'kind':'county','name':row['county'],'slug':county_slug,'town':town,'href':county_href,'lat':lat,'lon':lon})
 points=county_points+exact_points
 profiles=exact_points[:18]
 robots='noindex,follow' if request.args else 'index,follow'
 map_url=current_site()+'/map'
 schema_items=[]
 for item in county_points[:47]:
  schema_items.append({'@type':'ListItem','position':len(schema_items)+1,'name':item['name']+' County directory','url':current_site()+item['href'].split('?',1)[0]})
 for item in profiles[:100]:
  schema_items.append({'@type':'ListItem','position':len(schema_items)+1,'name':item['name'],'url':current_site()+'/school/'+item['slug']})
 schema={'@context':'https://schema.org','@type':'CollectionPage','name':'Map of Schools in Kenya','url':map_url,'description':'Explore Kenyan school and institution profiles by county, with exact campus pins shown separately from county reference locations.','mainEntity':{'@type':'ItemList','itemListElement':schema_items}}
 return page('map',includeLeaflet=True,mapSchools=points,mapSchoolProfiles=profiles,filters={'county':county,'category':category,'q':query},counties=COUNTIES,metaTitle='Map of Schools in Kenya | School Locations by County',metaDescription='Explore schools across Kenya on an interactive map. See county-level school coverage and separately identified campus locations where exact coordinates have been submitted.',canonical=map_url,robots=robots,structured_data=schema)

@app.get('/school/<slug>/claim')
def school_claim_page(slug):
 with conn() as c: row=c.execute("SELECT id,name,slug,county,town FROM schools WHERE slug=? AND status='published'",(slug,)).fetchone()
 if not row:abort(404)
 return page('claim-school',school=dict(row),sent=request.args.get('sent')=='1',metaTitle='Claim School Profile | Kenya Schools',robots='noindex,nofollow')

@app.post('/school/<slug>/claim')
@limiter.limit('5 per hour')
def school_claim_submit(slug):
 name=safe(request.form.get('contact_name'),120); role=safe(request.form.get('role'),100); phone=safe(request.form.get('phone'),60); email=safe(request.form.get('email'),160)
 message=safe(request.form.get('message'),1500); evidence=safe_url(request.form.get('evidence_url'))
 password=request.form.get('owner_password',''); password_confirm=request.form.get('owner_password_confirm','')
 if not name or not role or not phone:return error_page('Complete your claim request','Enter your name, role at the institution and phone number.')
 if len(password.encode())<10 or len(password.encode())>72 or password!=password_confirm:return error_page('Choose a secure password','Create a password between 10 and 72 bytes and enter it the same way twice.')
 if not email and not message and not evidence:return error_page('Add a way to verify your request','Provide an official email address, a public evidence link or explain how the team can verify your connection to the institution.')
 with conn() as c:
  school=c.execute("SELECT id,name FROM schools WHERE slug=? AND status='published'",(slug,)).fetchone()
  if not school:abort(404)
  duplicate=c.execute("SELECT id FROM school_claim_requests WHERE school_id=? AND phone=? AND status='pending' LIMIT 1",(school['id'],phone)).fetchone()
  if duplicate:return redirect('/school/'+slug+'/claim?sent=1')
  cur=c.execute('INSERT INTO school_claim_requests(school_id,contact_name,role,phone,email,evidence_url,message,created_at) VALUES(?,?,?,?,?,?,?,?)',(school['id'],name,role,phone,email,evidence,message,now()))
  password_hash=bcrypt.hashpw(password.encode(),bcrypt.gensalt()).decode()
  c.execute('INSERT INTO school_claim_passwords(claim_id,password_hash,created_at) VALUES(?,?,?)',(cur.lastrowid,password_hash,now()))
 audit('school_profile_claim_received','school_claim',cur.lastrowid,school['name']+' · '+name)
 return redirect('/school/'+slug+'/claim?sent=1')


def school_owner_required():
 if not session.get('schoolOwnerId') or not session.get('schoolOwnerSchoolId'):
  return redirect('/school-owner/login')
 with conn() as c:
  valid=c.execute('SELECT id FROM school_owner_accounts WHERE id=? AND school_id=? AND active=1',(session['schoolOwnerId'],session['schoolOwnerSchoolId'])).fetchone()
 if not valid:
  session.pop('schoolOwnerId',None); session.pop('schoolOwnerSchoolId',None); session.pop('ownerCsrfToken',None)
  return redirect('/school-owner/login?access=inactive')
 return None

def school_owner_guard():
 r=school_owner_required()
 if r:return r
 supplied=safe(request.form.get('_csrf'),100); expected=safe(session.get('ownerCsrfToken'),100)
 if not supplied or not expected or not hmac.compare_digest(supplied,expected):
  return error_page('Session check failed','Reload your school workspace and try again.',403)
 return None

@app.route('/school-owner/login',methods=['GET','POST'])
@limiter.limit('8 per hour',methods=['POST'])
def school_owner_login():
 if request.method=='GET':
  return page('school-owner-login',error='',inactive=request.args.get('access')=='inactive',metaTitle='School Owner Sign In | Kenya Schools',metaDescription='Sign in to manage your institution profile on Kenya Schools.',robots='noindex,nofollow')
 phone=safe(request.form.get('phone'),60); password=request.form.get('password','')
 digits=normalise_contact(phone)
 with conn() as c:
  rows=c.execute('SELECT * FROM school_owner_accounts WHERE active=1').fetchall()
 candidates=[dict(x) for x in rows if normalise_contact(x['phone'])==digits or (x['email'] and x['email'].lower()==phone.lower())]
 account=next((item for item in candidates if bcrypt.checkpw(password.encode(),item['password_hash'].encode())),None)
 if not account:
  return page('school-owner-login',error='Those sign-in details did not match an approved school owner account.',inactive=False,metaTitle='School Owner Sign In | Kenya Schools',metaDescription='Sign in to manage your institution profile.',robots='noindex,nofollow'),401
 session.clear()
 try: app.session_interface.regenerate(session)
 except Exception: pass
 session['schoolOwnerId']=account['id']; session['schoolOwnerSchoolId']=account['school_id']; session['ownerCsrfToken']=secrets.token_hex(32); session.permanent=True
 with conn() as c:c.execute('UPDATE school_owner_accounts SET last_login_at=? WHERE id=?',(now(),account['id']))
 return redirect('/school-owner')

@app.post('/school-owner/logout')
def school_owner_logout():
 if not session.get('schoolOwnerId'):return redirect('/school-owner/login')
 r=school_owner_guard()
 if r:return r
 session.clear(); return redirect('/school-owner/login')

@app.get('/school-owner')
def school_owner_dashboard():
 r=school_owner_required()
 if r:return r
 with conn() as c:
  school=c.execute("SELECT * FROM schools WHERE id=? AND status='published'",(session['schoolOwnerSchoolId'],)).fetchone()
  if not school:abort(404)
  updates=[dict(x) for x in c.execute('SELECT * FROM school_owner_update_requests WHERE owner_id=? ORDER BY id DESC LIMIT 8',(session['schoolOwnerId'],)).fetchall()]
  notices=[dict(x) for x in c.execute('SELECT * FROM school_intake_notices WHERE owner_id=? ORDER BY id DESC LIMIT 12',(session['schoolOwnerId'],)).fetchall()]
 if not school:abort(404)
 return page('school-owner-dashboard',school=dict(school),updates=updates,notices=notices,ownerCsrfToken=session.get('ownerCsrfToken',''),metaTitle='School Owner Workspace | Kenya Schools',metaDescription='Manage your institution profile and submit admissions updates.',robots='noindex,nofollow')

@app.post('/school-owner/profile')
@limiter.limit('10 per hour')
def school_owner_profile_submit():
 r=school_owner_guard()
 if r:return r
 allowed={'description':2500,'website':500,'email':160,'phone':60,'whatsapp':60,'curriculum':200,'levels':200,'fees_range':120,'video_url':500}
 changes={key:(safe_url(request.form.get(key)) if key in ('website','video_url') else safe(request.form.get(key),limit)) for key,limit in allowed.items()}
 for key in ('website','video_url'):
  if safe(request.form.get(key),500) and not changes[key]:return error_page('Invalid website link','Enter a complete https:// or http:// address.')
 with conn() as c:
  current_school=c.execute('SELECT * FROM schools WHERE id=?',(session['schoolOwnerSchoolId'],)).fetchone()
 if not current_school:abort(404)
 changes={key:value for key,value in changes.items() if str(value or '')!=str(current_school[key] or '')}
 image=request.files.get('cover_photo')
 if image and image.filename:
  ext=Path(secure_filename(image.filename)).suffix.lower()
  mime_ext={'image/jpeg':('.jpg','.jpeg'),'image/png':('.png',),'image/webp':('.webp',)}
  if image.mimetype not in mime_ext or ext not in mime_ext.get(image.mimetype,()):return error_page('Unsupported photo','Upload a JPG, PNG or WebP campus photograph.')
  image.seek(0,2); size=image.tell(); image.seek(0)
  if size>8*1024*1024:return error_page('Photo too large','The campus photograph must be 8 MB or smaller.')
  filename='owner-school-'+str(session['schoolOwnerSchoolId'])+'-'+secrets.token_hex(6)+ext
  image.save(UPLOAD/filename); changes['cover_path']='/uploads/'+filename
 if not changes:return error_page('No profile changes','The information is already up to date. Make a change or upload a new photograph before submitting.')
 with conn() as c:
  pending=c.execute("SELECT id FROM school_owner_update_requests WHERE owner_id=? AND status='pending' LIMIT 1",(session['schoolOwnerId'],)).fetchone()
  if pending:return error_page('Update awaiting review','Your previous profile update is still awaiting admin review.')
  c.execute("INSERT INTO school_owner_update_requests(school_id,owner_id,changes_json,status,created_at) VALUES(?,?,?,'pending',?)",(session['schoolOwnerSchoolId'],session['schoolOwnerId'],json.dumps(changes,ensure_ascii=False),now()))
 audit('school_owner_profile_update_submitted','school',session['schoolOwnerSchoolId'],'Owner submitted profile changes for review')
 return redirect('/school-owner?submitted=1')

@app.post('/school-owner/intakes')
@limiter.limit('8 per hour')
def school_owner_intake_submit():
 r=school_owner_guard()
 if r:return r
 title=safe(request.form.get('title'),140); body=safe(request.form.get('body'),1800)
 start=safe(request.form.get('start_date'),20); end=safe(request.form.get('end_date'),20); raw_link=safe(request.form.get('application_url'),500); link=safe_url(raw_link)
 if raw_link and not link:return error_page('Invalid application link','Use a complete https:// or http:// link.')
 if not title or len(body)<20:return error_page('Complete the intake notice','Add a clear title and at least 20 characters of useful admissions information.')
 for date_value in (start,end):
  if date_value:
   try:datetime.strptime(date_value,'%Y-%m-%d')
   except ValueError:return error_page('Invalid intake date','Use a valid calendar date.')
 if start and end and end<start:return error_page('Check the intake dates','The closing date cannot be earlier than the start date.')
 if link and urlparse(link).scheme not in ('http','https'):return error_page('Invalid application link','Use a complete https:// or http:// link.')
 with conn() as c:
  c.execute("INSERT INTO school_intake_notices(school_id,owner_id,title,body,start_date,end_date,application_url,status,created_at) VALUES(?,?,?,?,?,?,?,'pending',?)",(session['schoolOwnerSchoolId'],session['schoolOwnerId'],title,body,start,end,link,now()))
 audit('school_owner_intake_submitted','school',session['schoolOwnerSchoolId'],title)
 return redirect('/school-owner?intake=1')

@app.post('/admin/owner-updates/<int:update_id>/review')
def admin_owner_update_review(update_id):
 r=admin_guard()
 if r:return r
 decision=safe(request.form.get('decision'),20)
 if decision not in ('approved','rejected'):return error_page('Choose a decision','Select approve or reject.',400)
 with conn() as c:
  item=c.execute('SELECT * FROM school_owner_update_requests WHERE id=?',(update_id,)).fetchone()
  if not item:abort(404)
  if item['status']!='pending':return redirect('/admin/claims')
  if decision=='approved':
   changes=json.loads(item['changes_json'] or '{}')
   allowed={'description','website','email','phone','whatsapp','curriculum','levels','fees_range','video_url','cover_path'}
   changes={k:v for k,v in changes.items() if k in allowed}
   if changes:
    sets=','.join(f'{k}=?' for k in changes)
    c.execute(f'UPDATE schools SET {sets},updated_at=? WHERE id=?',(*changes.values(),now(),item['school_id']))
  c.execute('UPDATE school_owner_update_requests SET status=?,reviewed_at=? WHERE id=?',(decision,now(),update_id))
 audit('school_owner_update_'+decision,'school_owner_update',update_id,'Owner profile update '+decision)
 return redirect('/admin/claims')

@app.post('/admin/intakes/<int:intake_id>/review')
def admin_intake_review(intake_id):
 r=admin_guard()
 if r:return r
 decision=safe(request.form.get('decision'),20)
 if decision not in ('approved','rejected'):return error_page('Choose a decision','Select approve or reject.',400)
 with conn() as c:
  item=c.execute('SELECT * FROM school_intake_notices WHERE id=?',(intake_id,)).fetchone()
  if not item:abort(404)
  c.execute('UPDATE school_intake_notices SET status=?,reviewed_at=? WHERE id=?',(decision,now(),intake_id))
 audit('school_intake_'+decision,'school_intake',intake_id,'School intake notice '+decision)
 return redirect('/admin/claims')

@app.post('/admin/owners/<int:owner_id>/toggle')
def admin_owner_toggle(owner_id):
 r=admin_guard()
 if r:return r
 with conn() as c:
  account=c.execute('SELECT * FROM school_owner_accounts WHERE id=?',(owner_id,)).fetchone()
  if not account:abort(404)
  active=0 if account['active'] else 1
  c.execute('UPDATE school_owner_accounts SET active=? WHERE id=?',(active,owner_id))
 audit('school_owner_access_changed','school_owner',owner_id,'Owner access '+('enabled' if active else 'disabled'))
 return redirect('/admin/claims')

@app.get('/school/<slug>')
def school_profile(slug):
 t=now()
 with conn() as c:
  row=c.execute("SELECT *,CASE WHEN promotion_tier<>'none' AND promotion_expires_at>? THEN promotion_tier ELSE 'none' END AS active_promotion_tier, COALESCE((SELECT ROUND(AVG(r.rating),1) FROM institution_reviews r WHERE r.school_id=schools.id AND r.status='approved'),0) AS average_rating, (SELECT COUNT(*) FROM institution_reviews r WHERE r.school_id=schools.id AND r.status='approved') AS review_count FROM schools WHERE slug=?",(t,slug)).fetchone()
  if not row or row['status']!='published' or (not row['is_seeded'] and row['expires_at'] and row['expires_at']<=t):abort(404)
  c.execute('UPDATE schools SET views=views+1 WHERE id=?',(row['id'],)); school=dict(row)
  public_reviews=[dict(x) for x in c.execute("SELECT reviewer_name,relationship,rating,review_text,created_at FROM institution_reviews WHERE school_id=? AND status='approved' ORDER BY created_at DESC LIMIT 20",(row['id'],)).fetchall()]
  intake_notices=[dict(x) for x in c.execute("SELECT title,body,start_date,end_date,application_url,created_at FROM school_intake_notices WHERE school_id=? AND status='approved' AND (end_date='' OR end_date IS NULL OR end_date>=date('now')) ORDER BY id DESC LIMIT 8",(row['id'],)).fetchall()]
  campuses=[dict(x) for x in c.execute("SELECT id,name,slug,campus_name,town,county,category,trust_status FROM schools WHERE parent_institution_id=? AND status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) ORDER BY COALESCE(NULLIF(campus_name,''),name) COLLATE NOCASE",(row['id'],t)).fetchall()]
  parent_institution=None
  if row['parent_institution_id']:
   parent_row=c.execute('SELECT name,slug,category FROM schools WHERE id=?',(row['parent_institution_id'],)).fetchone()
   parent_institution=dict(parent_row) if parent_row else None
 related=active_schools('AND id<>? AND (county=? OR category=?)',[school['id'],school['county'],school['category']])[:4]
 try:photos=json.loads(school.get('photos_json') or '[]')
 except:photos=[]
 if not photos and school.get('cover_path'):photos=[school['cover_path']]
 ctx=base_context()
 origin=current_site()
 location_text=', '.join(x for x in [school.get('address'),school.get('town'),school.get('county'),'Kenya'] if x)
 has_exact_pin=school.get('latitude') is not None and school.get('longitude') is not None
 map_query=f"{school['latitude']},{school['longitude']}" if has_exact_pin else location_text or school['name']+' Kenya'
 map_search_query=quote_plus(map_query)
 map_embed_url='https://maps.google.com/maps?q='+map_search_query+'&output=embed'
 map_directions_url='https://www.google.com/maps/dir/?api=1&destination='+map_search_query
 photo_paths=[]
 for item in [school.get('cover_path')]+photos:
  if item and item not in photo_paths and not str(item).endswith('/school-hero.webp'):
   photo_paths.append(item)
 photo_urls=[public_image_url(item,origin) for item in photo_paths]
 profile_location=', '.join(x for x in [school.get('town'),school.get('county'),'Kenya'] if x)
 profile_description=safe(school.get('description'),240)
 if not profile_description:
  parts=[school['name']]
  if school.get('ownership'): parts.append(school['ownership'].lower())
  if school.get('levels'): parts.append(school['levels'].lower())
  parts.append('institution in '+(profile_location or 'Kenya'))
  profile_description='Explore '+', '.join(parts)+'. View the location map, campus photographs and available contact information.'
 schema_type='CollegeOrUniversity' if school['category']=='university' else ('EducationalOrganization' if school['category']=='college' else 'School')
 address_schema={'@type':'PostalAddress','addressLocality':school.get('town') or '', 'addressRegion':school.get('county') or '', 'addressCountry':'KE'}
 if school.get('address'): address_schema['streetAddress']=school['address']
 entity={'@id':origin+'/school/'+slug+'#institution','@type':schema_type,'name':school['name'],'url':origin+'/school/'+slug,'description':profile_description,'address':address_schema,'telephone':school.get('phone') or None,'email':school.get('email') or None,'hasMap':map_directions_url}
 if photo_urls: entity['image']=photo_urls
 if has_exact_pin: entity['geo']={'@type':'GeoCoordinates','latitude':school['latitude'],'longitude':school['longitude']}
 webpage_schema={'@type':'WebPage','@id':origin+'/school/'+slug+'#webpage','url':origin+'/school/'+slug,'name':school['name']+' | Kenya Schools','mainEntity':{'@id':origin+'/school/'+slug+'#institution'}}
 if photo_urls: webpage_schema['primaryImageOfPage']=photo_urls[0]
 structured_profile={'@context':'https://schema.org','@graph':[entity,webpage_schema,{'@type':'BreadcrumbList','itemListElement':[{'@type':'ListItem','position':1,'name':'Home','item':origin+'/'},{'@type':'ListItem','position':2,'name':'Schools','item':origin+'/schools'},{'@type':'ListItem','position':3,'name':school['name'],'item':origin+'/school/'+slug}]}]}
 ctx.update(metaTitle=f"{school['name']} in {profile_location or 'Kenya'} | Kenya Schools Directory",metaDescription=profile_description[:160],canonical=origin+'/school/'+slug,school=school,related=related,photos=photos,campuses=campuses,parentInstitution=parent_institution,publicReviews=public_reviews,intakeNotices=intake_notices,enquirySent=request.args.get('enquiry')=='sent',reviewSent=request.args.get('review')=='published',reviewPending=request.args.get('review')=='check',reviewDuplicate=request.args.get('review')=='duplicate',pageImage=photo_urls[0] if photo_urls else '',pageImageAlt=f"{school['name']} campus in {profile_location}",mapEmbedUrl=map_embed_url,mapDirectionsUrl=map_directions_url,hasExactPin=has_exact_pin,schoolWhatsappUrl=school_whatsapp_url(school.get('whatsapp'),school['name']),structured_data=structured_profile)

 return render_template('school.html',**ctx)
@app.post('/school/<slug>/enquiry')
@limiter.limit('8 per hour')
def enquiry(slug):
 with conn() as c:school=c.execute("SELECT id,slug FROM schools WHERE slug=? AND status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?)",(slug,now())).fetchone()
 if not school:abort(404)
 if safe(request.form.get('website_url'),160):return redirect('/school/'+slug+'?enquiry=sent')
 name=safe(request.form.get('name'),120); msg=safe(request.form.get('message'),2000)
 if not name or len(msg)<10:return error_page('Please complete the enquiry','Enter your name and a message of at least 10 characters.')
 with conn() as c:
  cur=c.execute('INSERT INTO enquiries(school_id,name,email,phone,message,created_at) VALUES(?,?,?,?,?,?)',(school['id'],name,safe(request.form.get('email'),160),safe(request.form.get('phone'),60),msg,now()))
  token=issue_message_access(c,'enquiry',cur.lastrowid)
 audit('parent_enquiry_received','school',school['id'],name); return redirect('/conversation/'+token)
@app.post('/school/<slug>/review')
@limiter.limit('3 per hour')
def submit_review(slug):
 with conn() as c:
  school=c.execute("SELECT id,slug FROM schools WHERE slug=? AND status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?)",(slug,now())).fetchone()
 if not school:abort(404)
 # A hidden honeypot field catches basic automated spam without collecting extra personal data.
 if safe(request.form.get('website_url'),200):return redirect('/school/'+slug+'#reviews')
 name=safe(request.form.get('reviewer_name'),100)
 relationship=safe(request.form.get('relationship'),40)
 try: rating=int(request.form.get('rating','0'))
 except (TypeError,ValueError): rating=0
 message=safe(request.form.get('review_text'),1200)
 allowed_relationships=('Parent / guardian','Current student','Former student','Staff member','Other')
 if not name or relationship not in allowed_relationships or rating not in (1,2,3,4,5) or len(message)<20:
  return error_page('Please check your review','Enter your name, choose how you know the institution, select a 1–5 rating and write at least 20 characters.')
 status='approved'
 review_time=now()
 looks_spam=bool(re.search(r'(https?://|www\.)',message,re.I)) or len(set(message.lower().split()))<=2
 duplicate=False
 with conn() as c:
  duplicate=bool(c.execute("SELECT id FROM institution_reviews WHERE school_id=? AND lower(trim(reviewer_name))=lower(trim(?)) AND lower(trim(review_text))=lower(trim(?)) AND created_at>=? LIMIT 1",(school['id'],name,message,(datetime.now(timezone.utc)-timedelta(days=90)).isoformat())).fetchone())
  if duplicate:status='duplicate'
  elif looks_spam:status='pending'
  else:
   status='approved'
   c.execute('INSERT INTO institution_reviews(school_id,reviewer_name,relationship,rating,review_text,status,created_at,moderated_at) VALUES(?,?,?,?,?,?,?,?)',(school['id'],name,relationship,rating,message,status,review_time,review_time))
  if not duplicate and status=='pending':
   c.execute('INSERT INTO institution_reviews(school_id,reviewer_name,relationship,rating,review_text,status,created_at) VALUES(?,?,?,?,?,?,?)',(school['id'],name,relationship,rating,message,status,review_time))
 if duplicate:
  audit('duplicate_review_blocked','review',None,f"Repeated review blocked for school {school['id']}")
  return redirect('/school/'+slug+'?review=duplicate#reviews')
 audit('institution_review_submitted','review',None,f"Review submitted for school {school['id']}; status={status}")
 return redirect('/school/'+slug+('?review=check' if status=='pending' else '?review=published')+'#reviews')

@app.get('/r/<code>')
def referral_redirect(code):
 code=safe(code,24).upper()
 with conn() as c:partner=c.execute("SELECT code FROM referral_partners WHERE code=? AND status='active'",(code,)).fetchone()
 if not partner:return redirect('/invite-and-earn?invalid=1')
 response=redirect('/advertise')
 response.set_cookie('schools_referral',referral_serializer.dumps(code),max_age=30*24*60*60,httponly=True,samesite='Lax',secure=PROD,path='/')
 return response

@app.route('/invite-and-earn',methods=['GET','POST'])
@limiter.limit('5 per hour',methods=['POST'])
def invite_and_earn():
 if request.method=='GET':
  return page('invite',registered=False,invalid=request.args.get('invalid')=='1',metaTitle='Invite & Earn KES 1,000 | Kenya Schools',metaDescription='Refer a new school to Kenya Schools and earn a KES 1,000 reward when it completes its first eligible paid advert.')
 if safe(request.form.get('website_url'),150):return redirect('/invite-and-earn?registered=1')
 name=safe(request.form.get('full_name'),120); phone=safe(request.form.get('phone'),50); email=safe(request.form.get('email'),160)
 digits=normalise_contact(phone)
 if len(digits)==9:phone='+254'+digits
 if not name or len(digits)!=9 or digits[0] not in ('1','7'):
  return page('invite',registered=False,error='Enter your name and a valid mobile number.',metaTitle='Invite & Earn KES 1,000 | Kenya Schools',metaDescription='Join the Kenya Schools referral programme.')
 if request.form.get('accept_terms')!='1':
  return page('invite',registered=False,error='Please read and accept the referral programme terms to continue.',metaTitle='Invite & Earn KES 1,000 | Kenya Schools',metaDescription='Join the Kenya Schools referral programme.')
 code=secrets.token_hex(6).upper(); token=secrets.token_urlsafe(32); token_hash=sha256(token.encode()).hexdigest()
 try:
  with conn() as c:
   prior=c.execute('SELECT phone FROM referral_partners').fetchall()
   if any(normalise_contact(row['phone'])==digits for row in prior):raise sqlite3.IntegrityError('phone already registered')
   c.execute('INSERT INTO referral_partners(full_name,phone,email,code,dashboard_token_hash,status,created_at) VALUES(?,?,?,?,?,?,?)',(name,phone,email,code,token_hash,'active',now()))
 except sqlite3.IntegrityError:
  return page('invite',registered=False,error='A referral profile already exists for this phone number. Use its saved private dashboard link, or contact the Kenya Schools team for help recovering access.',metaTitle='Invite & Earn KES 1,000 | Kenya Schools',metaDescription='Join the Kenya Schools referral programme.')
 audit('referral_partner_registered','referrer',None,f'{name} registered a referral profile')
 dashboard_url=current_site()+'/invite/dashboard/'+token
 return page('invite',registered=True,referralLink=current_site()+'/r/'+code,dashboardUrl=dashboard_url,metaTitle='Your Kenya Schools Invite Link',metaDescription='Your referral profile is ready. Save your private dashboard link.')

@app.get('/invite/dashboard/<token>')
def invite_dashboard(token):
 token=safe(token,100)
 if len(token)<32:abort(404)
 token_hash=sha256(token.encode()).hexdigest()
 with conn() as c:
  partner=c.execute("SELECT * FROM referral_partners WHERE dashboard_token_hash=?",(token_hash,)).fetchone()
  if not partner:abort(404)
  partner=dict(partner)
  c.execute("UPDATE referral_rewards SET status='payable' WHERE status='pending_clearance' AND available_at<=?",(now(),))
  referrals=[dict(x) for x in c.execute("SELECT sr.status,sr.created_at,sr.converted_at,s.name AS school_name,COALESCE(rr.status,'not_earned') AS reward_status,COALESCE(rr.amount_kes,0) AS reward_amount,rr.available_at,rr.paid_at FROM school_referrals sr JOIN schools s ON s.id=sr.school_id LEFT JOIN referral_rewards rr ON rr.referral_id=sr.id WHERE sr.referrer_id=? ORDER BY sr.id DESC LIMIT 100",(partner['id'],)).fetchall()]
 summary=referral_reward_summary(partner['id'])
 return page('invite-dashboard',partner=partner,summary=summary,referrals=referrals,referralLink=current_site()+'/r/'+partner['code'],metaTitle='Your Referral Dashboard | Kenya Schools',metaDescription='Track your Kenya Schools referrals and rewards.',robots='noindex,nofollow',canonical=current_site()+'/invite-and-earn')

@app.get('/advertise')
def advertise():
 tier=request.args.get('tier','none')
 tier=tier if tier in ('none','vip','vvip') else 'none'
 try: days=int(request.args.get('days','30'))
 except (TypeError,ValueError): days=30
 days=days if days in PROMOTION_DURATIONS else 30
 return page('advertise',sent=request.args.get('sent')=='1',referralApplied=bool(current_referral_partner()),
  packagePrices=PROMOTION_PRICES,selectedTier=tier,selectedDuration=days,
  submittedPrice=promotion_price(tier,days) if tier!='none' and request.args.get('sent')=='1' else None)
@app.post('/advertise')
@limiter.limit('8 per hour')
def advertise_post():
 if safe(request.form.get('website_confirm'),150):return redirect('/advertise?sent=1')
 name=safe(request.form.get('name'),160)
 owner_name=safe(request.form.get('contact_name'),120); owner_phone=safe(request.form.get('phone'),60); owner_email=safe(request.form.get('account_email'),160)
 if not name:return error_page('School name required','Please enter the institution name and submit again.')
 if not owner_name or not owner_phone:return error_page('Contact details required','Enter the account holder name and phone number so the submission can be linked to a customer record.')
 lat_raw=safe(request.form.get('latitude'),40); lon_raw=safe(request.form.get('longitude'),40)
 latitude=safe_coordinate(lat_raw,-5.0,5.5) if lat_raw else None
 longitude=safe_coordinate(lon_raw,33.5,42.5) if lon_raw else None
 if bool(lat_raw)!=bool(lon_raw) or (lat_raw and latitude is None) or (lon_raw and longitude is None):return error_page('Invalid map coordinates','Enter both a valid latitude and longitude for the campus, or leave both fields blank.')
 slug=slugify(name)+'-'+secrets.token_hex(2)
 photos=[]; files=request.files.getlist('photos')
 if len(files)>6:return error_page('Too many photos','Please upload no more than six photos.')
 for f in files:
  if not f.filename:continue
  ext=Path(secure_filename(f.filename)).suffix.lower()
  allowed_mimes={'image/jpeg':('.jpg','.jpeg'),'image/png':('.png',),'image/webp':('.webp',)}
  if f.mimetype not in allowed_mimes or ext not in allowed_mimes.get(f.mimetype,()):return error_page('Unsupported image','Please upload JPG, PNG or WebP images only.')
  f.seek(0,2); size=f.tell(); f.seek(0)
  if size>8*1024*1024:return error_page('Image too large','Each photo must be 8MB or smaller.')
  fn=f"{slug}-campus-photo-{len(photos)+1}-{secrets.token_hex(3)}{ext}"; f.save(UPLOAD/fn); photos.append('/uploads/'+fn)
 with conn() as c:account_rows=c.execute('SELECT id,phone FROM customer_accounts').fetchall()
 existing_account=next((row for row in account_rows if normalise_contact(row['phone'])==normalise_contact(owner_phone)),None)
 account_id=existing_account['id'] if existing_account else get_or_create_customer(owner_name,owner_phone,owner_email)
 tier=request.form.get('requested_tier','none'); tier=tier if tier in ('none','vip','vvip') else 'none'
 try: duration_days=int(request.form.get('promotion_duration_days','30'))
 except (TypeError,ValueError): duration_days=30
 duration_days=duration_days if duration_days in PROMOTION_DURATIONS else 30
 package_amount=promotion_price(tier,duration_days) if tier!='none' else 0
 t=now()
 vals=[name,slug,safe(request.form.get('category'),30) or 'school',safe(request.form.get('ownership'),40),safe(request.form.get('levels'),150),safe(request.form.get('county'),80),safe(request.form.get('town'),80),safe(request.form.get('accommodation'),40),safe(request.form.get('gender'),40),safe(request.form.get('curriculum'),100),safe(request.form.get('fees_range'),100),safe(request.form.get('address'),250),latitude,longitude,safe(request.form.get('school_phone'),60),safe(request.form.get('whatsapp'),60),safe(request.form.get('email'),160),safe_url(request.form.get('website')),safe(request.form.get('description'),2500),photos[0] if photos else '',json.dumps(photos),safe_url(request.form.get('video_url')),tier,duration_days,t,t,account_id]
 partner=current_referral_partner(); referral_id=None
 # Only a genuinely new customer account can be attributed. Self-referrals are excluded.
 self_referral=bool(partner and (normalise_contact(partner['phone'])==normalise_contact(owner_phone) or (partner['email'] and partner['email'].lower()==owner_email.lower())))
 with conn() as c:
  cur=c.execute("INSERT INTO schools(name,slug,category,ownership,levels,county,town,accommodation,gender,curriculum,fees_range,address,latitude,longitude,phone,whatsapp,email,website,description,cover_path,photos_json,video_url,trust_status,promotion_tier,requested_tier,requested_duration_days,status,source_note,is_seeded,created_at,updated_at,owner_account_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'unverified','none',?,?,'pending','',0,?,?,?)",vals)
  school_id=cur.lastrowid
  prior_same_partner_account=False
  if partner and existing_account:
   prior_same_partner_account=bool(c.execute('SELECT id FROM school_referrals WHERE account_id=? AND referrer_id=? LIMIT 1',(account_id,partner['id'])).fetchone())
  # A contact that was created by this same partner's first referral may submit
  # another distinct institution. Existing accounts from before the programme
  # are not eligible, and a contact can never be attributed to a second partner.
  if partner and (not existing_account or prior_same_partner_account) and not self_referral:
   duplicate=c.execute("SELECT id FROM schools WHERE id<>? AND lower(name)=lower(?) AND lower(county)=lower(?) AND status IN ('published','pending') LIMIT 1",(school_id,name,safe(request.form.get('county'),80))).fetchone()
   if not duplicate:
    # account_id is unique in this anti-abuse table. Link the first institution;
    # further distinct schools from the same referred customer use NULL here.
    prior_account_referral=c.execute('SELECT id FROM school_referrals WHERE account_id=? LIMIT 1',(account_id,)).fetchone()
    referral_account_id=None if prior_account_referral else account_id
    cur_ref=c.execute('INSERT INTO school_referrals(referrer_id,school_id,account_id,referral_code,status,created_at) VALUES(?,?,?,?,?,?)',(partner['id'],school_id,referral_account_id,partner['code'],'registered',now()))
    referral_id=cur_ref.lastrowid
  if tier in ('vip','vvip'):
   package_label=f'{tier.upper()} · {duration_days} days · KES {package_amount:,}'
   c.execute('INSERT INTO payment_records(account_id,school_id,referral_id,purpose,tier,duration_days,amount,status,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
    (account_id,school_id,referral_id,'Institution promotion',tier,duration_days,str(package_amount),'awaiting_payment',
     f'{package_label}. Confirm the exact payment and M-PESA reference. Promotion activates after payment is confirmed and the institution profile is published.',now()))
 audit('school_submitted','school',school_id,name)
 response=redirect(f'/advertise?sent=1&tier={tier}&days={duration_days}')
 response.delete_cookie('schools_referral',path='/')
 return response
@app.get('/school-portal')
def portal():
 pricing=portal_pricing()
 return page('portal',sent=request.args.get('sent')=='1',portalPackages=PORTAL_PACKAGES,portalFeatures=PORTAL_FEATURES,portalPricing=pricing,metaTitle='School Website & Portal Development | Kenya Schools')
@app.post('/school-portal')
@limiter.limit('8 per hour')
def portal_post():
 name=safe(request.form.get('contact_name'),120); inst=safe(request.form.get('institution'),160); phone=safe(request.form.get('phone'),60)
 email=safe(request.form.get('email'),160)
 if not name or not inst or not phone:return error_page('Please complete the request','Enter your name, institution and phone number so we can follow up.')
 package=safe(request.form.get('package'),20)
 selected=request.form.getlist('features')
 try: quote=calculate_portal_quote(package,selected,portal_pricing())
 except ValueError as exc:return error_page('Choose a portal package',str(exc))
 custom=safe(request.form.get('requirements'),2000)
 brief=safe(request.form.get('message'),1500)
 requirements={'package':package,'features':[item['key'] for item in quote['features']],'custom_requirements':custom,'message':brief}
 tracking_code='KS-'+secrets.token_hex(4).upper()
 access_token=secrets.token_urlsafe(32)
 pricing_ready=bool(quote['pricing_configured'])
 status='new' if pricing_ready else 'awaiting_quote'
 amount=quote['deposit_amount'] if pricing_ready else None
 account_id=None
 try: account_id=get_or_create_customer(name,phone,email)
 except Exception: pass
 with conn() as c:
  cur=c.execute('INSERT INTO portal_enquiries(contact_name,institution,phone,email,message,created_at,tracking_code,access_token_hash,requirements_json,quote_breakdown_json,quote_total,deposit_amount,portal_status,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
   (name,inst,phone,email,brief,now(),tracking_code,sha256(access_token.encode()).hexdigest(),json.dumps(requirements),json.dumps(quote),quote.get('first_year_total') if pricing_ready else None,amount,status,now()))
  portal_id=cur.lastrowid
  payment_notes=json.dumps({'quote':quote,'development_total':quote.get('one_time_total'),'first_year_total':quote.get('first_year_total'),'deposit_percent':quote.get('deposit_percent'),'deposit_amount':amount,'balance_after_deposit':quote.get('balance_after_deposit')},ensure_ascii=False)
  if account_id:
   c.execute('INSERT INTO payment_records(account_id,purpose,tier,duration_days,amount,status,notes,created_at,portal_enquiry_id) VALUES(?,?,?,?,?,?,?,?,?)',
    (account_id,'School portal development',package,365,str(amount if amount is not None else ''),'awaiting_payment' if pricing_ready else 'awaiting_quote',payment_notes,now(),portal_id))
  else:
   c.execute('INSERT INTO payment_records(purpose,tier,duration_days,amount,status,notes,created_at,portal_enquiry_id) VALUES(?,?,?,?,?,?,?,?)',
    ('School portal development',package,365,str(amount if amount is not None else ''),'awaiting_payment' if pricing_ready else 'awaiting_quote',payment_notes,now(),portal_id))
 audit('school_portal_request_received','portal',portal_id,inst+' · '+tracking_code)
 return redirect('/track-portal/'+tracking_code+'?key='+access_token)

@app.get('/track-portal/<tracking_code>')
def track_portal(tracking_code):
 key=safe(request.args.get('key'),120)
 if not key:return error_page('Tracking link required','Open the private tracking link sent when the portal request was submitted.',403)
 digest=sha256(key.encode()).hexdigest()
 with conn() as c:
  row=c.execute('SELECT * FROM portal_enquiries WHERE tracking_code=? AND access_token_hash=?',(tracking_code,digest)).fetchone()
  if not row:abort(404)
  updates=[dict(x) for x in c.execute("SELECT * FROM message_thread_replies WHERE message_type='portal' AND message_id=? ORDER BY id ASC",(row['id'],)).fetchall()]
 try: quote=json.loads(row['quote_breakdown_json'] or '{}')
 except Exception: quote={}
 try: reqs=json.loads(row['requirements_json'] or '{}')
 except Exception: reqs={}
 return page('track-portal',portalRequest=dict(row),trackingKey=key,portalQuote=quote,portalRequirements=reqs,portalUpdates=updates,portalStatuses=PORTAL_STATUS,metaTitle='Track Your School Portal | Kenya Schools',robots='noindex,nofollow')

@app.post('/track-portal/<tracking_code>/reply')
@limiter.limit('12 per hour')
def track_portal_reply(tracking_code):
 key=safe(request.form.get('key'),120); text_value=safe(request.form.get('reply_text'),2000)
 if not key or len(text_value)<2:return error_page('Reply not ready','Enter a message before submitting.')
 digest=sha256(key.encode()).hexdigest()
 with conn() as c:
  row=c.execute('SELECT id FROM portal_enquiries WHERE tracking_code=? AND access_token_hash=?',(tracking_code,digest)).fetchone()
  if not row:abort(404)
  c.execute("INSERT INTO message_thread_replies(message_type,message_id,sender_type,reply_text,created_at) VALUES('portal',?,'visitor',?,?)",(row['id'],text_value,now()))
 audit('portal_client_update','portal',row['id'],'Client replied through private tracking page')
 return redirect('/track-portal/'+tracking_code+'?key='+key+'#conversation')

@app.get('/portal-demo')
def portal_demo(): return page('portal-demo',metaTitle='Sample School Website & Portal | Kenya Schools',robots='noindex,nofollow')
@app.get('/campus-living')
def campus():
 # This legacy local marketplace route previously showed an empty-state page.
 # Public Campus Living navigation now consistently opens the dedicated hub.
 return redirect('https://trorinovationstech.co.ke/',code=302)
@app.post('/campus-living')
@limiter.limit('8 per hour')
def campus_post():
 if safe(request.form.get('website_confirm'),150):return redirect('/campus-living?sent=1')
 title=safe(request.form.get('title'),160)
 if not title:return error_page('Listing title required','Please enter a title for the accommodation listing.')
 contact_name=safe(request.form.get('contact_name'),120)
 if not contact_name or not safe(request.form.get('contact'),60):return error_page('Contact details required','Enter the advertiser name and phone number so this listing can be linked to a customer record.')
 account_id=get_or_create_customer(contact_name,request.form.get('contact'),request.form.get('email',''))
 vals=[title,safe(request.form.get('property_type'),80),safe(request.form.get('institution'),160),safe(request.form.get('county'),80),safe(request.form.get('town'),80),safe(request.form.get('price'),80),safe(request.form.get('contact'),80),safe(request.form.get('description'),1500),'pending',now(),account_id]
 with conn() as c:c.execute('INSERT INTO properties(title,property_type,institution,county,town,price,contact,description,status,created_at,owner_account_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',vals)
 audit('property_submitted','property',None,title); return redirect('/campus-living?sent=1')
# -----------------------------------------------------------------------------
# Global Opportunities — supervised intake and verified information directory
# -----------------------------------------------------------------------------
def global_setting(key, default=''):
 with conn() as c:row=c.execute('SELECT value FROM site_settings WHERE key=?',(key,)).fetchone()
 return row['value'] if row else default

def global_service_flags():
 with conn() as c:
  values={r['key']:r['value'] for r in c.execute("SELECT key,value FROM site_settings WHERE key LIKE 'global_%'")}
 study_on=values.get('global_study_authorized','1')=='1'
 work_on=values.get('global_employment_authorized','1')=='1'
 plans_on=values.get('global_plans_active','1')=='1'
 return {'study_active':study_on,'employment_active':work_on,'plans_active':plans_on}

def public_global_offers(country='', offer_type=''):
 flags=global_service_flags()
 conditions=["status='verified'"]
 params=[]
 if country:
  conditions.append("(lower(country)=lower(?) OR lower(country)='global / multiple destinations')"); params.append(country)
 if offer_type:
  conditions.append('opportunity_type=?'); params.append(offer_type)
 # Public listings respect only the administrator's pathway on/off controls.
 with conn() as c:
  rows=[dict(r) for r in c.execute('SELECT * FROM global_opportunities WHERE '+' AND '.join(conditions)+" AND (deadline='' OR date(deadline)>=date('now')) ORDER BY CASE WHEN deadline<>'' THEN deadline ELSE '9999-12-31' END,created_at DESC LIMIT 120",params).fetchall()]
 filtered=[]
 for row in rows:
  if row['opportunity_type'] in ('study','scholarship') and flags['study_active']:
   filtered.append(row)
  elif row['opportunity_type']=='employment' and flags['employment_active']:
   filtered.append(row)
 return filtered

def global_intake_reference(prefix='GO'):
 return prefix+'-'+datetime.now(timezone.utc).strftime('%y%m')+'-'+secrets.token_hex(3).upper()

def global_audit(action, record_type, record_id=None, detail=''):
 with conn() as c:
  c.execute('INSERT INTO global_service_audit(action,record_type,record_id,detail,created_at) VALUES(?,?,?,?,?)',
            (safe(action,80),safe(record_type,50),record_id,safe(detail,1000),now()))

@app.get('/opportunities-abroad')
def global_opportunities_home():
 flags=global_service_flags()
 offers=public_global_offers()[:6]
 with conn() as c:
  counts={
   'applicants':c.execute('SELECT COUNT(*) FROM global_applicant_intakes').fetchone()[0],
   'providers':c.execute("SELECT COUNT(*) FROM global_provider_requests WHERE status='approved'").fetchone()[0],
   'offers':len(offers),
  }
 return page('opportunities-abroad',destinations=GLOBAL_DESTINATIONS,plans=global_plan_catalog(),
             offers=offers,flags=flags,counts=counts,
             canonical=current_site()+'/opportunities-abroad',robots='index,follow')

@app.get('/opportunities-abroad/<country_slug>')
def global_country_page(country_slug):
 destination=GLOBAL_DESTINATION_BY_SLUG.get(country_slug)
 if not destination: abort(404)
 offers=public_global_offers(country=destination['name'])
 return page('global-country',destination=destination,offers=offers,flags=global_service_flags(),
             destinations=GLOBAL_DESTINATIONS,canonical=current_site()+'/opportunities-abroad/'+country_slug,
             robots='index,follow')

@app.get('/opportunities-abroad/listings')
def global_opportunity_listings():
 offer_type=safe(request.args.get('type'),20)
 if offer_type not in ('','study','scholarship','employment'): offer_type=''
 country=safe(request.args.get('country'),80)
 offers=public_global_offers(country=country,offer_type=offer_type)
 return page('global-listings',offers=offers,destinations=GLOBAL_DESTINATIONS,
             selectedCountry=country,selectedType=offer_type,flags=global_service_flags(),
             canonical=current_site()+'/opportunities-abroad/listings',robots='index,follow')

@app.get('/global-opportunity/<int:offer_id>')
def global_opportunity_detail(offer_id):
 offers=public_global_offers()
 offer=next((row for row in offers if int(row['id'])==offer_id),None)
 if not offer: abort(404)
 return page('global-offer',offer=offer,flags=global_service_flags(),
             canonical=current_site()+'/global-opportunity/'+str(offer_id),robots='index,follow')

@app.get('/opportunities-abroad/apply')
def global_applicant_form():
 pathway=safe(request.args.get('pathway'),30)
 if pathway not in GLOBAL_PATHWAYS:pathway='study'
 return page('global-apply',destinations=GLOBAL_DESTINATIONS,plans=global_plan_catalog(),
             selectedPathway=pathway,flags=global_service_flags(),
             metaTitle='Register Interest in Global Opportunities | Kenya Schools',
             metaDescription='Share your study, scholarship or overseas-work interests with the Kenya Schools Global Opportunities team.',
             canonical=current_site()+'/opportunities-abroad/apply',robots='noindex,nofollow')

@app.post('/opportunities-abroad/apply')
@limiter.limit('5 per hour')
def global_applicant_submit():
 if safe(request.form.get('company_website'),180):return redirect('/opportunities-abroad/thanks')
 full_name=safe(request.form.get('full_name'),120); email=safe(request.form.get('email'),160).lower()
 phone=safe(request.form.get('phone'),40); pathway=safe(request.form.get('pathway'),30)
 qualification=safe(request.form.get('highest_qualification'),100); grade=safe(request.form.get('grade_or_result'),100); budget=safe(request.form.get('budget_range'),100); subject=safe(request.form.get('qualification_subject'),120)
 try: budget_comfort=max(0,min(100000000,int(request.form.get('budget_comfort_kes') or 0)))
 except (TypeError,ValueError): budget_comfort=0
 try: budget_max=max(0,min(100000000,int(request.form.get('budget_max_kes') or 0)))
 except (TypeError,ValueError): budget_max=0
 budget_basis=safe(request.form.get('budget_basis'),30) or 'annual'
 target=safe(request.form.get('target_course_or_role'),160); experience=safe(request.form.get('experience_level'),80)
 english=safe(request.form.get('english_level'),80); funding=safe(request.form.get('funding_need'),80)
 start=safe(request.form.get('preferred_start'),40); plan=safe(request.form.get('plan_interest'),20)
 chosen=[x for x in request.form.getlist('preferred_countries') if x in {d['name'] for d in GLOBAL_DESTINATIONS}]
 consent=request.form.get('consent')=='1'; password=request.form.get('account_password') or ''
 confirm=request.form.get('account_password_confirm') or ''; question=safe(request.form.get('security_question'),180)
 answer=safe(request.form.get('security_answer'),180).casefold()
 valid_questions={'What was the name of your first school?','What was the name of your first teacher?','What was the first town you lived in?','What was the name of your childhood best friend?','What was your first memorable nickname?'}
 if pathway not in GLOBAL_PATHWAYS:return error_page('Choose a pathway','Select study, scholarships or overseas work before submitting.')
 if not full_name or not email or '@' not in email or not phone or len(phone)<7:return error_page('Check your contact details','Enter your name, a valid email address and a phone number.')
 if budget_basis not in ('annual','full_programme','semester'):return error_page('Check your budget period','Choose whether your budget is per year, per semester or for the full programme.')
 if budget_comfort and budget_max and budget_max < budget_comfort:return error_page('Check your budget limits','Your maximum budget must be equal to or higher than your comfortable budget.')
 if not chosen:return error_page('Choose a destination','Select at least one country that interests you.')
 if not consent:return error_page('Consent is required','Please agree to the privacy and contact statement before submitting.')
 if len(password)<12 or password!=confirm:return error_page('Create a stronger password','Use at least 12 characters and enter the same password twice.')
 if question not in valid_questions or len(answer)<4:return error_page('Set your recovery question','Choose a security question and give an answer of at least four characters. Keep it memorable but hard to guess.')
 if pathway in ('study','scholarship'):
  if plan not in GLOBAL_PLANS:plan='basic'
 else:plan=''
 ref=global_intake_reference('GO'); stamp=now(); account_id='KS-GO-'+secrets.token_hex(4).upper()
 with conn() as c:
  if c.execute('SELECT 1 FROM global_applicant_intakes WHERE email=?',(email,)).fetchone():
   return error_page('Email already registered','Sign in with your existing Global Opportunities ID, or use Forgot password.')
  c.execute('''INSERT INTO global_applicant_intakes
   (reference,full_name,email,phone,pathway,highest_qualification,grade_or_result,budget_range,budget_comfort_kes,budget_max_kes,budget_basis,qualification_subject,target_course_or_role,experience_level,english_level,funding_need,preferred_start,preferred_countries_json,plan_interest,consent_at,status,created_at,updated_at,account_id,password_hash,security_question,security_answer_hash)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
   (ref,full_name,email,phone,pathway,qualification,grade,budget,budget_comfort,budget_max,budget_basis,subject,target,experience,english,funding,start,json.dumps(chosen,ensure_ascii=False),plan,stamp,'new',stamp,stamp,account_id,global_password_hash(password),question,global_security_answer_hash(answer)))
  applicant_id=c.execute('SELECT last_insert_rowid()').fetchone()[0]
 global_audit('applicant_account_created','applicant',applicant_id,account_id+' · '+pathway)
 session['global_new_account_id']=account_id
 return redirect('/my-opportunities/welcome?ref='+quote_plus(ref))

@app.get('/opportunities-abroad/thanks')
def global_applicant_thanks():
 ref=safe(request.args.get('ref'),40)
 return page('global-thanks',reference=ref,flags=global_service_flags(),
             metaTitle='Interest Received | Global Opportunities',robots='noindex,nofollow')

@app.get('/opportunities-abroad/partner')
def global_partner_form():
 return page('global-partner',destinations=GLOBAL_DESTINATIONS,partnerFees=global_partner_fee_catalog(),
             metaTitle='Partner with Global Opportunities | Kenya Schools',
             metaDescription='Institutions, scholarship sponsors and employers can request verification before publishing opportunities.',
             canonical=current_site()+'/opportunities-abroad/partner',robots='noindex,nofollow')

@app.post('/opportunities-abroad/partner')
@limiter.limit('4 per hour')
def global_partner_submit():
 if safe(request.form.get('company_website'),180): return redirect('/opportunities-abroad/partner?sent=1')
 organisation=safe(request.form.get('organisation_name'),180)
 provider_type=safe(request.form.get('provider_type'),30)
 country=safe(request.form.get('country'),80)
 contact=safe(request.form.get('contact_name'),120)
 email=safe(request.form.get('official_email'),160).lower()
 phone=safe(request.form.get('official_phone'),50)
 website=safe_url(request.form.get('website'))
 registration=safe(request.form.get('registration_reference'),150)
 offer_type=safe(request.form.get('offer_type'),30)
 summary=safe(request.form.get('offer_summary'),1800)
 password=request.form.get('account_password') or ''
 password_confirm=request.form.get('account_password_confirm') or ''
 consent=request.form.get('consent')=='1'
 allowed_provider={'institution','employer','sponsor','licensed_agency'}
 provider_offer_types={'institution':{'study'},'employer':{'employment'},'sponsor':{'study','scholarship'},'licensed_agency':{'employment'}}
 if not all((organisation,provider_type in allowed_provider,country,contact,email,'@' in email,phone,offer_type in provider_offer_types.get(provider_type,set()),len(summary)>=20,consent)):
  return error_page('Check the partner details','Choose an offer type that matches your organisation, and complete the official contact and consent fields.')
 if len(password)<12 or password!=password_confirm:
  return error_page('Check your account password','Use at least 12 characters and enter the same password twice.')
 ref=global_intake_reference('PR'); stamp=now()
 fee_catalog=global_partner_fee_catalog()
 membership_fee=int(fee_catalog.get(provider_type,{}).get('price',0))
 with conn() as c:
  if c.execute('SELECT 1 FROM global_provider_accounts WHERE email=?',(email,)).fetchone():
   return error_page('Account email already registered','Use the existing provider sign-in or contact support about your organisation.')
  c.execute('''INSERT INTO global_provider_requests
   (reference,organisation_name,provider_type,country,contact_name,official_email,official_phone,website,
    registration_reference,offer_type,offer_summary,membership_fee_kes,consent_at,status,created_at,updated_at)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
   (ref,organisation,provider_type,country,contact,email,phone,website,registration,offer_type,summary,membership_fee,stamp,'pending',stamp,stamp))
  provider_request_id=c.execute('SELECT last_insert_rowid()').fetchone()[0]
  c.execute('''INSERT INTO global_provider_accounts(provider_request_id,email,password_hash,created_at)
               VALUES(?,?,?,?)''',(provider_request_id,email,bcrypt.hashpw(password.encode(),bcrypt.gensalt()),stamp))
 global_audit('provider_verification_requested','provider',provider_request_id,ref+' · '+organisation)
 return redirect('/opportunities-abroad/partner?sent=1&ref='+quote_plus(ref))

def current_global_provider():
 account_id=session.get('global_provider_account_id')
 if not account_id:return None
 with conn() as c:
  row=c.execute('''SELECT a.id AS account_id,a.email,a.active,r.*
                   FROM global_provider_accounts a JOIN global_provider_requests r ON r.id=a.provider_request_id
                   WHERE a.id=?''',(account_id,)).fetchone()
 if not row or not row['active'] or row['status']!='approved':return None
 return dict(row)

def provider_csrf_ok():
 submitted=safe(request.form.get('_provider_csrf'),120)
 expected=safe(session.get('globalProviderCSRF'),120)
 return bool(submitted and expected and hmac.compare_digest(submitted,expected))

@app.route('/partner/login',methods=['GET','POST'])
@limiter.limit('8 per 15 minutes',methods=['POST'])
def global_provider_login():
 if request.method=='GET':
  if current_global_provider():return redirect('/partner/workspace')
  return page('global-provider-login',error='',metaTitle='Verified Partner Sign In | Global Opportunities',robots='noindex,nofollow')
 email=safe(request.form.get('email'),160).lower()
 password=request.form.get('password') or ''
 with conn() as c:
  account=c.execute('''SELECT a.*,r.status AS provider_status,r.organisation_name
                       FROM global_provider_accounts a JOIN global_provider_requests r ON r.id=a.provider_request_id
                       WHERE a.email=? AND a.active=1''',(email,)).fetchone()
 if not account or not bcrypt.checkpw(password.encode(),account['password_hash']):
  return page('global-provider-login',error='Email or password was not recognised.',metaTitle='Verified Partner Sign In | Global Opportunities',robots='noindex,nofollow'),401
 if account['provider_status']!='approved':
  message='Your verification request is still under review.' if account['provider_status'] in ('pending','needs_info') else 'This provider account is not approved for access. Contact support if you believe this is an error.'
  return page('global-provider-login',error=message,metaTitle='Verified Partner Sign In | Global Opportunities',robots='noindex,nofollow'),403
 session['global_provider_account_id']=account['id']
 session['globalProviderCSRF']=secrets.token_urlsafe(32)
 with conn() as c:c.execute('UPDATE global_provider_accounts SET last_login_at=? WHERE id=?',(now(),account['id']))
 global_audit('provider_account_login','provider',account['provider_request_id'],account['email'])
 return redirect('/partner/workspace')

@app.get('/partner/workspace')
def global_provider_workspace():
 provider=current_global_provider()
 if not provider:return redirect('/partner/login')
 with conn() as c:
  offers=[dict(r) for r in c.execute('SELECT * FROM global_opportunities WHERE provider_request_id=? ORDER BY id DESC LIMIT 100',(provider['id'],)).fetchall()]
 return page('global-provider-workspace',provider=provider,offers=offers,destinations=GLOBAL_DESTINATIONS,
             providerCSRF=session.get('globalProviderCSRF',''),robots='noindex,nofollow',
             metaTitle='Partner Workspace | Global Opportunities')

@app.post('/partner/opportunities')
def global_provider_submit_opportunity():
 provider=current_global_provider()
 if not provider:return redirect('/partner/login')
 if not provider_csrf_ok():return error_page('Session check failed','Reload your partner workspace and try again.',403)
 title=safe(request.form.get('title'),180)
 typ=safe(request.form.get('opportunity_type'),30)
 country=safe(request.form.get('country'),80)
 organisation=safe(request.form.get('institution_or_employer'),180)
 programme=safe(request.form.get('programme_or_role'),180)
 level=safe(request.form.get('study_level'),100)
 field=safe(request.form.get('field_or_sector'),120)
 funding=safe(request.form.get('funding_or_salary'),120)
 try: estimated_cost, cost_basis, confirmed_funding, funding_status = global_cost_fields_from_form(request.form)
 except ValueError as exc: return error_page('Check the cost details',str(exc),400)
 eligibility=safe(request.form.get('eligibility_summary'),1200)
 deadline=safe(request.form.get('deadline'),20)
 official=safe_url(request.form.get('official_url'))
 summary=safe(request.form.get('summary'),1600)
 allowed_types={'institution':{'study'},'sponsor':{'scholarship','study'},'employer':{'employment'},'licensed_agency':{'employment'}}
 if not all((title,typ in allowed_types.get(provider['provider_type'],set()),country in {d['name'] for d in GLOBAL_DESTINATIONS},organisation,eligibility,official.startswith('https://'),len(summary)>=20)):
  return error_page('Check the opportunity details','Complete all required details and use an official HTTPS application page for an opportunity type allowed for your organisation.',400)
 if deadline:
  try:datetime.strptime(deadline,'%Y-%m-%d')
  except ValueError:return error_page('Check the deadline','Choose a valid deadline date.',400)
 stamp=now()
 with conn() as c:
  c.execute('''INSERT INTO global_opportunities
   (provider_request_id,provider_name,title,opportunity_type,country,institution_or_employer,programme_or_role,study_level,field_or_sector,
    funding_or_salary,estimated_cost_kes,cost_basis,confirmed_funding_kes,funding_status,eligibility_summary,deadline,official_url,summary,status,created_at,updated_at)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?)''',
   (provider['id'],provider['organisation_name'],title,typ,country,organisation,programme,level,field,funding,estimated_cost,cost_basis,confirmed_funding,funding_status,eligibility,deadline,official,summary,stamp,stamp))
  offer_id=c.execute('SELECT last_insert_rowid()').fetchone()[0]
 global_audit('provider_opportunity_submitted','opportunity',offer_id,provider['organisation_name'])
 return redirect('/partner/workspace?submitted=1')

@app.post('/partner/logout')
def global_provider_logout():
 if not provider_csrf_ok():return error_page('Session check failed','Reload the page and try again.',403)
 session.pop('global_provider_account_id',None);session.pop('globalProviderCSRF',None)
 return redirect('/partner/login')

def global_traffic_summary():
 # Uses the site's existing opt-in analytics. A unique visitor is a distinct
 # first-party browser cookie, not a guaranteed one-human/one-device identity.
 with conn() as c:
  where="(path LIKE '/opportunities-abroad%' OR path LIKE '/partner/%')"
  total=c.execute(f'SELECT COUNT(*) FROM visitor_events WHERE {where}').fetchone()[0]
  unique=c.execute(f'SELECT COUNT(DISTINCT visitor_key) FROM visitor_events WHERE {where}').fetchone()[0]
  views7=c.execute(f"SELECT COUNT(*) FROM visitor_events WHERE {where} AND datetime(created_at)>=datetime('now','-7 days')").fetchone()[0]
  unique7=c.execute(f"SELECT COUNT(DISTINCT visitor_key) FROM visitor_events WHERE {where} AND datetime(created_at)>=datetime('now','-7 days')").fetchone()[0]
  views30=c.execute(f"SELECT COUNT(*) FROM visitor_events WHERE {where} AND datetime(created_at)>=datetime('now','-30 days')").fetchone()[0]
  unique30=c.execute(f"SELECT COUNT(DISTINCT visitor_key) FROM visitor_events WHERE {where} AND datetime(created_at)>=datetime('now','-30 days')").fetchone()[0]
  top=[dict(r) for r in c.execute(f"SELECT path,COUNT(*) AS views,COUNT(DISTINCT visitor_key) AS unique_browsers FROM visitor_events WHERE {where} GROUP BY path ORDER BY views DESC LIMIT 8").fetchall()]
  daily=[dict(r) for r in c.execute(f"SELECT date(created_at) AS day,COUNT(*) AS views,COUNT(DISTINCT visitor_key) AS unique_browsers FROM visitor_events WHERE {where} AND datetime(created_at)>=datetime('now','-13 days') GROUP BY date(created_at) ORDER BY day").fetchall()]
  agents=[r['user_agent'] or '' for r in c.execute(f"SELECT user_agent FROM visitor_events WHERE {where} GROUP BY visitor_key ORDER BY MAX(id) DESC LIMIT 500").fetchall()]
 devices={'Mobile':0,'Desktop':0,'Tablet':0,'Other':0}
 for ua in agents:
  u=ua.lower()
  if any(x in u for x in ('ipad','tablet')): devices['Tablet']+=1
  elif any(x in u for x in ('mobile','android','iphone')): devices['Mobile']+=1
  elif any(x in u for x in ('windows','macintosh','linux','x11')): devices['Desktop']+=1
  else: devices['Other']+=1
 return {'views_total':total,'unique_total':unique,'views_7d':views7,'unique_7d':unique7,
         'views_30d':views30,'unique_30d':unique30,'top_pages':top,'daily':daily,'devices_sample':devices,
         'tracked_note':'Counts include only visitors who accepted the site analytics cookie. Unique browsers are an estimate, not verified people.'}

@app.get('/admin/global-opportunities')
def admin_global_opportunities():
 r=admin_required()
 if r:return r
 with conn() as c:
  applicants=[dict(x) for x in c.execute('SELECT * FROM global_applicant_intakes ORDER BY CASE status WHEN \'new\' THEN 0 WHEN \'reviewing\' THEN 1 ELSE 2 END,id DESC LIMIT 150').fetchall()]
  for item in applicants:
   try:item['preferred_countries']=json.loads(item.get('preferred_countries_json') or '[]')
   except Exception:item['preferred_countries']=[]
  providers=[dict(x) for x in c.execute('SELECT * FROM global_provider_requests ORDER BY CASE status WHEN \'pending\' THEN 0 WHEN \'needs_info\' THEN 1 ELSE 2 END,id DESC LIMIT 100').fetchall()]
  for item in providers:item['whatsapp_digits']=normalise_whatsapp(item.get('official_phone',''))
  opportunities=[dict(x) for x in c.execute('SELECT * FROM global_opportunities ORDER BY id DESC LIMIT 100').fetchall()]
  stats={
   'applicants_new':c.execute("SELECT COUNT(*) FROM global_applicant_intakes WHERE status='new'").fetchone()[0],
   'applicants_total':c.execute('SELECT COUNT(*) FROM global_applicant_intakes').fetchone()[0],
   'providers_pending':c.execute("SELECT COUNT(*) FROM global_provider_requests WHERE status='pending'").fetchone()[0],
   'providers_total':c.execute('SELECT COUNT(*) FROM global_provider_requests').fetchone()[0],
   'offers_draft':c.execute("SELECT COUNT(*) FROM global_opportunities WHERE status='draft'").fetchone()[0],
   'offers_verified':c.execute("SELECT COUNT(*) FROM global_opportunities WHERE status='verified'").fetchone()[0],
  }
  settings={r['key']:r['value'] for r in c.execute("SELECT key,value FROM site_settings WHERE key LIKE 'global_%'")}
  globalMatches=[dict(x) for x in c.execute("SELECT m.*,a.full_name,a.account_id,a.email,a.phone,o.title,o.country,o.opportunity_type,o.estimated_cost_kes,o.cost_basis,o.confirmed_funding_kes,o.funding_status FROM global_matches m JOIN global_applicant_intakes a ON a.id=m.applicant_id JOIN global_opportunities o ON o.id=m.opportunity_id ORDER BY CASE m.status WHEN 'pending_review' THEN 0 ELSE 1 END,m.match_score DESC LIMIT 150").fetchall()]
  globalPayments=[dict(x) for x in c.execute("SELECT p.*,a.full_name,a.account_id,a.email,a.phone FROM global_payment_requests p JOIN global_applicant_intakes a ON a.id=p.applicant_id ORDER BY CASE p.status WHEN 'submitted' THEN 0 WHEN 'requested' THEN 1 ELSE 2 END,p.id DESC LIMIT 100").fetchall()]
  globalFeeds=[dict(x) for x in c.execute('SELECT * FROM global_feed_sources ORDER BY id DESC').fetchall()]
  deadlineAlerts=[dict(x) for x in c.execute("SELECT id,title,country,opportunity_type,provider_name,deadline FROM global_opportunities WHERE status='verified' AND deadline<>'' AND date(deadline)>=date('now') AND date(deadline)<=date('now','+14 days') ORDER BY date(deadline),id DESC LIMIT 100").fetchall()]
  expiredOpportunityCount=c.execute("SELECT COUNT(*) FROM global_opportunities WHERE status='expired'").fetchone()[0]
  feedFailureCount=c.execute("SELECT COUNT(*) FROM global_feed_sources WHERE active=1 AND failure_streak>0").fetchone()[0]
  feedNeverCheckedCount=c.execute("SELECT COUNT(*) FROM global_feed_sources WHERE active=1 AND COALESCE(last_checked_at,'')=''").fetchone()[0]
  globalAccounts=[dict(x) for x in c.execute("SELECT id,reference,account_id,full_name,email,phone,pathway,status,monitoring_status,payment_state,created_at FROM global_applicant_intakes ORDER BY id DESC LIMIT 150").fetchall()]
  globalRuns=[dict(x) for x in c.execute('SELECT * FROM global_engine_runs ORDER BY id DESC LIMIT 10').fetchall()]
  globalApplications=[dict(x) for x in c.execute("SELECT ar.*,a.full_name,a.account_id,a.email,a.phone,o.title,o.country FROM global_application_requests ar JOIN global_applicant_intakes a ON a.id=ar.applicant_id JOIN global_matches m ON m.id=ar.match_id JOIN global_opportunities o ON o.id=m.opportunity_id ORDER BY ar.id DESC LIMIT 150").fetchall()]
 for item in applicants:
  item['whatsapp_digits']=normalise_whatsapp(item.get('phone',''))
 flags=global_service_flags()
 # Compute source health in Python so timestamps from older database versions remain safe.
 interval=max(15,int(global_setting('global_engine_interval_minutes','60')))
 now_utc=datetime.now(timezone.utc)
 for feed in globalFeeds:
  if not feed.get('active'):feed['health_status']='paused'
  elif not feed.get('last_checked_at'):feed['health_status']='never checked'
  elif int(feed.get('failure_streak') or 0)>0 or feed.get('last_error'):feed['health_status']='failing'
  else:
   try:
    checked_at=datetime.fromisoformat(feed['last_checked_at'].replace('Z','+00:00'))
    if checked_at.tzinfo is None:checked_at=checked_at.replace(tzinfo=timezone.utc)
    feed['health_status']='overdue' if (now_utc-checked_at).total_seconds()>max(interval*2,interval+15)*60 else 'healthy'
   except Exception:feed['health_status']='check timestamp'
 healthSummary={'failures':feedFailureCount,'never_checked':feedNeverCheckedCount,'overdue':sum(1 for f in globalFeeds if f.get('health_status')=='overdue'),'upcoming_deadlines':len(deadlineAlerts),'expired':expiredOpportunityCount}
 traffic=global_traffic_summary()
 ctx=base_context()
 ctx.update(robots='noindex,nofollow',metaTitle='Global Opportunities Admin | Kenya Schools',activeAdminPage='global-opportunities',
            applicants=applicants,providers=providers,globalOffers=opportunities,globalStats=stats,globalFlags=flags,globalSettings=settings,
            plans=global_plan_catalog(),partnerFees=global_partner_fee_catalog(),traffic=traffic,destinations=GLOBAL_DESTINATIONS,globalMatches=globalMatches,globalPayments=globalPayments,
            globalFeeds=globalFeeds,globalAccounts=globalAccounts,globalRuns=globalRuns,globalApplications=globalApplications,deadlineAlerts=deadlineAlerts,expiredOpportunityCount=expiredOpportunityCount,globalHealth=healthSummary,engineFlash=session.pop('global_engine_flash',''),
            recoveryCodeFlash=session.pop('global_recovery_code_flash',None))
 return render_template('admin-global-opportunities.html',**ctx)

@app.post('/admin/global-opportunities/applicants/<int:applicant_id>/review')
def admin_global_applicant_review(applicant_id):
 r=admin_guard()
 if r:return r
 status=safe(request.form.get('status'),30)
 note=safe(request.form.get('admin_note'),1200)
 if status not in ('new','reviewing','contacted','needs_info','not_suitable','closed'):
  return error_page('Invalid review status','Choose a valid applicant review status.',400)
 with conn() as c:
  cur=c.execute('UPDATE global_applicant_intakes SET status=?,admin_note=?,updated_at=? WHERE id=?',(status,note,now(),applicant_id))
  if cur.rowcount!=1:abort(404)
 global_audit('applicant_review_updated','applicant',applicant_id,status)
 return redirect('/admin/global-opportunities#applicants')

@app.post('/admin/global-opportunities/providers/<int:provider_id>/review')
def admin_global_provider_review(provider_id):
 r=admin_guard()
 if r:return r
 status=safe(request.form.get('status'),30)
 note=safe(request.form.get('admin_note'),1200)
 if status not in ('pending','needs_info','approved','rejected'):
  return error_page('Invalid provider status','Choose a valid provider decision.',400)
 with conn() as c:
  cur=c.execute('UPDATE global_provider_requests SET status=?,admin_note=?,updated_at=? WHERE id=?',(status,note,now(),provider_id))
  if cur.rowcount!=1:abort(404)
 global_audit('provider_verification_decision','provider',provider_id,status)
 return redirect('/admin/global-opportunities#providers')

@app.post('/admin/global-opportunities/offers/create')
def admin_global_offer_create():
 r=admin_guard()
 if r:return r
 provider=safe(request.form.get('provider_name'),180)
 title=safe(request.form.get('title'),180)
 typ=safe(request.form.get('opportunity_type'),30)
 country=safe(request.form.get('country'),80)
 organisation=safe(request.form.get('institution_or_employer'),180)
 programme=safe(request.form.get('programme_or_role'),180)
 level=safe(request.form.get('study_level'),100)
 field=safe(request.form.get('field_or_sector'),120)
 funding=safe(request.form.get('funding_or_salary'),120)
 try: estimated_cost, cost_basis, confirmed_funding, funding_status = global_cost_fields_from_form(request.form)
 except ValueError as exc: return error_page('Check the cost details',str(exc),400)
 eligibility=safe(request.form.get('eligibility_summary'),1200)
 deadline=safe(request.form.get('deadline'),20)
 official=safe_url(request.form.get('official_url'))
 summary=safe(request.form.get('summary'),1600)
 if not all((provider,title,typ in ('study','scholarship','employment'),country,organisation,eligibility,official.startswith('https://'),len(summary)>=20)):
  return error_page('Complete the opportunity','Enter the provider, title, type, country, official HTTPS link, eligibility and summary.',400)
 if country not in {d['name'] for d in GLOBAL_DESTINATIONS}:
  return error_page('Choose a supported destination','Select one of the supported destinations.',400)
 stamp=now()
 with conn() as c:
  c.execute('''INSERT INTO global_opportunities
   (provider_name,title,opportunity_type,country,institution_or_employer,programme_or_role,study_level,field_or_sector,
    funding_or_salary,estimated_cost_kes,cost_basis,confirmed_funding_kes,funding_status,eligibility_summary,deadline,official_url,summary,status,created_at,updated_at)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?)''',
   (provider,title,typ,country,organisation,programme,level,field,funding,estimated_cost,cost_basis,confirmed_funding,funding_status,eligibility,deadline,official,summary,stamp,stamp))
  offer_id=c.execute('SELECT last_insert_rowid()').fetchone()[0]
 global_audit('opportunity_record_created','opportunity',offer_id,title)
 return redirect('/admin/global-opportunities#opportunities')

@app.post('/admin/global-opportunities/offers/<int:offer_id>/edit')
def admin_global_offer_edit(offer_id):
 r=admin_guard()
 if r:return r
 title=safe(request.form.get('title'),180);typ=safe(request.form.get('opportunity_type'),30);country=safe(request.form.get('country'),80)
 provider=safe(request.form.get('provider_name'),180);organisation=safe(request.form.get('institution_or_employer'),180)
 programme=safe(request.form.get('programme_or_role'),180);level=safe(request.form.get('study_level'),100);field=safe(request.form.get('field_or_sector'),120)
 funding=safe(request.form.get('funding_or_salary'),120)
 try: estimated_cost,cost_basis,confirmed_funding,funding_status=global_cost_fields_from_form(request.form)
 except ValueError as exc: return error_page('Check the cost details',str(exc),400)
 eligibility=safe(request.form.get('eligibility_summary'),1200)
 deadline=safe(request.form.get('deadline'),20);official=safe_url(request.form.get('official_url'));summary=safe(request.form.get('summary'),1600)
 if not all((title,typ in ('study','scholarship','employment'),country in {d['name'] for d in GLOBAL_DESTINATIONS},provider,organisation,eligibility,official.startswith('https://'),len(summary)>=20)):
  return error_page('Complete the opportunity details','Check the title, provider, type, country, organisation, eligibility, official HTTPS link and summary.',400)
 if deadline:
  try:datetime.strptime(deadline,'%Y-%m-%d')
  except ValueError:return error_page('Check the deadline','Choose a valid date.',400)
 with conn() as c:
  cur=c.execute('''UPDATE global_opportunities SET provider_name=?,title=?,opportunity_type=?,country=?,institution_or_employer=?,programme_or_role=?,study_level=?,field_or_sector=?,funding_or_salary=?,estimated_cost_kes=?,cost_basis=?,confirmed_funding_kes=?,funding_status=?,eligibility_summary=?,deadline=?,official_url=?,summary=?,updated_at=? WHERE id=?''',(provider,title,typ,country,organisation,programme,level,field,funding,estimated_cost,cost_basis,confirmed_funding,funding_status,eligibility,deadline,official,summary,now(),offer_id))
  if not cur.rowcount:return error_page('Opportunity not found','This opportunity no longer exists.',404)
 global_audit('opportunity_details_edited','opportunity',offer_id,title)
 return redirect('/admin/global-opportunities#opportunities')

@app.post('/admin/global-opportunities/offers/<int:offer_id>/status')
def admin_global_offer_status(offer_id):
 r=admin_guard()
 if r:return r
 status=safe(request.form.get('status'),30)
 if status not in ('draft','verified','expired','rejected'):
  return error_page('Invalid opportunity status','Choose a valid opportunity status.',400)
 # Administrator review is the publication control; pathway switches only pause or resume visibility.
 flags=global_service_flags()
 with conn() as c:
  row=c.execute('SELECT * FROM global_opportunities WHERE id=?',(offer_id,)).fetchone()
  if not row:abort(404)
  if status=='verified' and row['opportunity_type'] in ('study','scholarship') and not flags['study_active']:
   return error_page('Study pathway is disabled','Enable the study pathway in Settings & systems before publishing study opportunities.',400)
  if status=='verified' and row['opportunity_type']=='employment' and not flags['employment_active']:
   return error_page('Employment pathway is disabled','Enable the employment pathway in Settings & systems before publishing employment opportunities.',400)
  c.execute('UPDATE global_opportunities SET status=?,verified_by=?,verified_at=?,updated_at=? WHERE id=?',
            (status,safe(session.get('adminUsername') or 'admin',100) if status=='verified' else '',now() if status=='verified' else '',now(),offer_id))
 global_audit('opportunity_status_changed','opportunity',offer_id,status)
 return redirect('/admin/global-opportunities#opportunities')

@app.post('/admin/global-opportunities/compliance')
def admin_global_compliance_save():
 r=admin_guard()
 if r:return r
 study_enabled='1' if request.form.get('study_enabled')=='1' else '0'
 work_enabled='1' if request.form.get('employment_enabled')=='1' else '0'
 plans_enabled='1' if request.form.get('plans_enabled')=='1' else '0'
 with conn() as c:
  for key,value in [('global_study_authorized',study_enabled),
                    ('global_employment_authorized',work_enabled),
                    ('global_plans_active',plans_enabled)]:
   c.execute('INSERT INTO site_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
 global_audit('global_operating_controls_updated','settings',None,'study='+study_enabled+'; employment='+work_enabled+'; plans='+plans_enabled)
 return redirect('/admin/global-opportunities#settings')


@app.post('/internal/global-opportunities/engine')
def global_engine_cron_endpoint():
 expected=os.environ.get('GLOBAL_ENGINE_CRON_TOKEN','').strip()
 supplied=request.headers.get('Authorization','')
 if len(expected)<32 or not hmac.compare_digest(supplied,'Bearer '+expected):abort(404)
 result=global_automation_tick(force=True,run_type='external_cron')
 return jsonify(result),200

@app.post('/admin/global-opportunities/engine/run')
def admin_global_engine_run():
 r=admin_guard()
 if r:return r
 result=global_automation_tick(force=True,run_type='manual_admin')
 session['global_engine_flash']=result.get('summary') or result.get('error') or 'Engine run completed.'
 return redirect('/admin/global-opportunities#engine')

@app.post('/admin/global-opportunities/feeds/add')
def admin_global_feed_add():
 r=admin_guard()
 if r:return r
 name=safe(request.form.get('source_name'),160);url=safe(request.form.get('feed_url'),500);country=safe(request.form.get('country'),80);typ=safe(request.form.get('opportunity_type'),30)
 category=safe(request.form.get('source_category'),40) or 'other'
 categories={'official_university','scholarship_organisation','government_portal','employer','approved_recruiter','other'}
 if not name or country not in {d['name'] for d in GLOBAL_DESTINATIONS} or typ not in ('study','scholarship','employment') or category not in categories or not global_safe_feed_url(url):return error_page('Check the source details','Use a public HTTPS RSS / Atom feed or official webpage, a supported destination, a source category and a valid opportunity type.',400)
 with conn() as c:
  if c.execute('SELECT 1 FROM global_feed_sources WHERE lower(feed_url)=lower(?)',(url,)).fetchone():return error_page('Source already added','This source URL is already monitored. Open the existing source and activate it if it is paused.',400)
  c.execute('INSERT INTO global_feed_sources(source_name,feed_url,country,opportunity_type,source_category,source_kind,created_at) VALUES(?,?,?,?,?,?,?)',(name,url,country,typ,category,'auto',now()))
 global_audit('global_feed_source_added','feed',None,name+' · '+url)
 return redirect('/admin/global-opportunities#sources')

@app.post('/admin/global-opportunities/feeds/<int:feed_id>/toggle')
def admin_global_feed_toggle(feed_id):
 r=admin_guard()
 if r:return r
 with conn() as c:c.execute('UPDATE global_feed_sources SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=?',(feed_id,))
 global_audit('global_feed_source_toggled','feed',feed_id,'active state toggled')
 return redirect('/admin/global-opportunities#sources')

@app.post('/admin/global-opportunities/matches/<int:match_id>/release')
def admin_global_match_release(match_id):
 r=admin_guard()
 if r:return r
 with conn() as c:
  row=c.execute("SELECT m.*,a.email,a.phone,a.full_name,a.pathway,o.title,o.opportunity_type FROM global_matches m JOIN global_applicant_intakes a ON a.id=m.applicant_id JOIN global_opportunities o ON o.id=m.opportunity_id WHERE m.id=?",(match_id,)).fetchone()
  if not row:return error_page('Match not found','This match no longer exists.',404)
  if row['budget_fit']=='over_budget' and request.form.get('confirm_over_budget')!='1':return error_page('Budget confirmation required','This opportunity exceeds the applicant maximum budget. Contact the applicant and explicitly confirm they wish to consider it before release.',400)
  flags=global_service_flags()
  if row['pathway'] in ('study','scholarship') and (not flags.get('study_active') or not flags.get('plans_active')):return error_page('Study matching is paused','Switch the study pathway and applicant plans back on in Settings & systems to release this match.',400)
  if row['pathway']=='employment' and not flags.get('employment_active'):return error_page('Employment pathway is paused','Switch the employment pathway back on in Settings & systems to release this match.',400)
  c.execute("UPDATE global_matches SET status='released',reviewed_at=?,notified_at=? WHERE id=?",(now(),now(),match_id))
  c.execute("INSERT INTO global_notifications(applicant_id,match_id,channel,status,recipient,subject,detail,created_at) VALUES(?,?, 'dashboard','available',?,?,?,?)",(row['applicant_id'],match_id,row['email'],'A potential opportunity match is ready',row['title'],now()))
 global_audit('global_match_released','match',match_id,row['title'])
 return redirect('/admin/global-opportunities#matches')

@app.post('/admin/global-opportunities/payments/<int:payment_id>/review')
def admin_global_payment_review(payment_id):
 r=admin_guard()
 if r:return r
 decision=safe(request.form.get('decision'),20);note=safe(request.form.get('admin_note'),500)
 if decision not in ('confirm','reject'):return error_page('Choose a payment decision','Select confirm or reject.',400)
 with conn() as c:
  payment=c.execute('SELECT * FROM global_payment_requests WHERE id=?',(payment_id,)).fetchone()
  if not payment:return error_page('Payment not found','This payment request no longer exists.',404)
  if decision=='confirm':
   if not safe(payment['submitted_reference'],100):return error_page('Payment reference required','Ask the applicant to submit the transaction reference before confirming payment.',400)
   days=max(30,min(365,int(global_setting('global_monitoring_days','180'))));start=datetime.now(timezone.utc);end=start+timedelta(days=days)
   applicant_state=c.execute('SELECT * FROM global_applicant_intakes WHERE id=?',(payment['applicant_id'],)).fetchone()
   if not applicant_state or applicant_state['pathway'] not in ('study','scholarship'):
    return error_page('Applicant pathway mismatch','This payment request is not linked to a study applicant.',400)
   if applicant_state['monitoring_status']=='active' and applicant_state['monitoring_ends_at']:
    try:end=max(end,datetime.fromisoformat(applicant_state['monitoring_ends_at'])+timedelta(days=days))
    except Exception:pass
    credits=int(applicant_state['credits_total'] or 0)+5
   else:credits=5
   c.execute("UPDATE global_payment_requests SET status='confirmed',confirmed_at=?,reviewed_by=?,admin_note=? WHERE id=?",(now(),safe(session.get('adminUsername') or 'admin',100),note,payment_id))
   c.execute("UPDATE global_applicant_intakes SET payment_state='confirmed',monitoring_status='active',monitoring_starts_at=CASE WHEN monitoring_starts_at='' THEN ? ELSE monitoring_starts_at END,monitoring_ends_at=?,plan_code=?,credits_total=?,admin_approved_at=? WHERE id=?",(start.isoformat(),end.isoformat(),payment['plan_code'],credits,now(),payment['applicant_id']))
  else:
   c.execute("UPDATE global_payment_requests SET status='rejected',reviewed_by=?,admin_note=? WHERE id=?",(safe(session.get('adminUsername') or 'admin',100),note,payment_id))
   c.execute("UPDATE global_applicant_intakes SET payment_state='rejected' WHERE id=?",(payment['applicant_id'],))
 global_audit('global_payment_reviewed','payment',payment_id,decision)
 return redirect('/admin/global-opportunities#payments')

@app.post('/admin/global-opportunities/applicants/<int:applicant_id>/reset-code')
def admin_global_applicant_reset_code(applicant_id):
 r=admin_guard()
 if r:return r
 code=secrets.token_urlsafe(9);expiry=(datetime.now(timezone.utc)+timedelta(hours=24)).isoformat()
 with conn() as c:
  target=c.execute('SELECT account_id FROM global_applicant_intakes WHERE id=?',(applicant_id,)).fetchone()
  if not target:return error_page('Applicant not found','This applicant account no longer exists.',404)
  if not target['account_id']:return error_page('No applicant account ID','This is a legacy enquiry without a login account.',400)
  cur=c.execute('UPDATE global_applicant_intakes SET admin_recovery_hash=?,admin_recovery_expires_at=? WHERE id=?',(global_account_hash(code),expiry,applicant_id))
 global_audit('admin_recovery_code_issued','applicant',applicant_id,'24-hour single-use code')
 session['global_recovery_code_flash']={'applicant_id':applicant_id,'code':code}
 return redirect('/admin/global-opportunities#accounts')

@app.post('/admin/global-opportunities/applicants/<int:applicant_id>/approve')
def admin_global_applicant_approve(applicant_id):
 r=admin_guard()
 if r:return r
 with conn() as c:row=c.execute('SELECT * FROM global_applicant_intakes WHERE id=?',(applicant_id,)).fetchone()
 if not row:return error_page('Applicant not found','This applicant account no longer exists.',404)
 if row['pathway']=='employment':
  days=max(30,min(365,int(global_setting('global_monitoring_days','180'))));start=datetime.now(timezone.utc);end=start+timedelta(days=days)
  with conn() as c:c.execute("UPDATE global_applicant_intakes SET monitoring_status='active',monitoring_starts_at=?,monitoring_ends_at=?,credits_total=0,admin_approved_at=?,status='approved',updated_at=? WHERE id=?",(start.isoformat(),end.isoformat(),now(),now(),applicant_id))
 else:
  with conn() as c:c.execute("UPDATE global_applicant_intakes SET monitoring_status='awaiting_payment',admin_approved_at=?,status='approved',updated_at=? WHERE id=?",(now(),now(),applicant_id))
 global_audit('applicant_approved_for_service','applicant',applicant_id,row['pathway'])
 return redirect('/admin/global-opportunities#applicants')


# ---- Release 22: applicant accounts, recovery, payments, feed discovery and matching ----
GLOBAL_SECURITY_QUESTIONS = (
 'What was the name of your first school?',
 'What was the name of your first teacher?',
 'What was the first town you lived in?',
 'What was the name of your childhood best friend?',
 'What was your first memorable nickname?'
)

def global_account_hash(value):
 return sha256((str(value or '')+'|'+app.secret_key).encode()).hexdigest()

def global_account_row(account_id):
 with conn() as c:row=c.execute('SELECT * FROM global_applicant_intakes WHERE account_id=?',(safe(account_id,40).upper(),)).fetchone()
 return dict(row) if row else None

def current_global_applicant():
 aid=session.get('global_applicant_id')
 if not aid:return None
 with conn() as c:row=c.execute('SELECT * FROM global_applicant_intakes WHERE id=?',(aid,)).fetchone()
 return dict(row) if row else None

def global_applicant_csrf_ok():
 submitted=safe(request.form.get('_applicant_csrf'),120);expected=safe(session.get('globalApplicantCSRF'),120)
 return bool(submitted and expected and hmac.compare_digest(submitted,expected))

def global_password_hash(password):
 return bcrypt.hashpw(sha256(password.encode()).digest(),bcrypt.gensalt())

def global_password_check(password,stored):
 try:return bool(stored) and bcrypt.checkpw(sha256(password.encode()).digest(),stored)
 except Exception:return False

def global_security_answer_hash(answer):
 return bcrypt.hashpw(sha256(answer.casefold().strip().encode()).digest(),bcrypt.gensalt())

def global_security_answer_check(answer,stored):
 try:return bool(stored) and bcrypt.checkpw(sha256(answer.casefold().strip().encode()).digest(),stored)
 except Exception:return False

def global_plan_catalog():
 return {key:{**value,'price':max(0,int(global_setting('global_plan_'+key+'_price',str(value['price']))))} for key,value in GLOBAL_PLANS.items()}

def global_partner_fee_catalog():
 return {key:{**value,'price':max(0,int(global_setting('global_partner_'+key+'_fee',str(value['price']))))} for key,value in GLOBAL_PARTNER_FEES.items()}

def global_password_valid(password):
 return isinstance(password,str) and len(password)>=12 and len(password)<=128

def global_issue_recovery_token(applicant_id,purpose='security_question',minutes=20):
 token=secrets.token_urlsafe(32); stamp=datetime.now(timezone.utc); expiry=(stamp+timedelta(minutes=minutes)).isoformat()
 with conn() as c:
  c.execute('UPDATE global_recovery_tokens SET used_at=? WHERE applicant_id=? AND used_at=\'\' AND expires_at<?',(now(),applicant_id,now()))
  c.execute('INSERT INTO global_recovery_tokens(applicant_id,token_hash,purpose,expires_at,created_at) VALUES(?,?,?,?,?)',(applicant_id,global_account_hash(token),purpose,expiry,now()))
 return token

def global_cost_fields_from_form(form):
 try: estimated=max(0,min(100000000,int(form.get('estimated_cost_kes') or 0)))
 except (TypeError,ValueError): estimated=0
 try: confirmed=max(0,min(100000000,int(form.get('confirmed_funding_kes') or 0)))
 except (TypeError,ValueError): confirmed=0
 basis=safe(form.get('cost_basis'),30) or 'unknown'
 funding_status=safe(form.get('funding_status'),30) or 'none'
 if basis not in ('annual','full_programme','semester','unknown'): basis='unknown'
 if funding_status not in ('none','unconfirmed','confirmed'): funding_status='none'
 if estimated<=0: basis='unknown'
 if confirmed<=0 and funding_status=='confirmed': funding_status='unconfirmed'
 if funding_status!='confirmed': confirmed=0
 if estimated>0 and basis=='unknown': raise ValueError('Select whether the cost is per year, per semester or for the full programme.')
 if confirmed>estimated: raise ValueError('Confirmed funding cannot exceed the estimated total cost.')
 return estimated,basis,confirmed,funding_status

def global_match_score(applicant,offer):
 reasons=[];score=0;budget_fit='unknown';net_cost=0;budget_basis=applicant.get('budget_basis') or 'annual'
 pathway=applicant.get('pathway','');typ=offer.get('opportunity_type','')
 if pathway=='study' and typ in ('study','scholarship'):score+=25;reasons.append('study pathway')
 elif pathway=='scholarship' and typ in ('scholarship','study'):score+=25;reasons.append('scholarship pathway')
 elif pathway=='employment' and typ=='employment':score+=25;reasons.append('employment pathway')
 else:return 0,'','unknown',0,'unknown'
 try:countries=json.loads(applicant.get('preferred_countries_json') or '[]')
 except Exception:countries=[]
 if offer.get('country') not in countries and offer.get('country')!='Global / multiple destinations':return 0,'','unknown',0,'unknown'
 score+=25;reasons.append('selected country' if offer.get('country') in countries else 'global destination')
 field=(applicant.get('qualification_subject') or '')+' '+(applicant.get('target_course_or_role') or '')
 target=' '.join([offer.get('field_or_sector') or '',offer.get('programme_or_role') or '',offer.get('summary') or '',offer.get('eligibility_summary') or ''])
 stop={'with','from','course','role','study','work','your','that','this','and','the','for','level','degree'}
 words={w for w in re.findall(r'[a-z]{4,}',field.lower()) if w not in stop}
 overlap=words.intersection(set(re.findall(r'[a-z]{4,}',target.lower())))
 if overlap:score+=min(30,10*len(overlap));reasons.append('related field: '+', '.join(sorted(overlap)[:4]))
 else:score-=15
 level=(applicant.get('highest_qualification') or '').lower();offer_level=(offer.get('study_level') or '').lower()
 if level and offer_level:
  if level in offer_level or offer_level in level:score+=15;reasons.append('qualification level appears compatible')
  else:score-=10;reasons.append('qualification level needs manual checking')
 elif offer_level:score+=3
 if applicant.get('funding_need')=='Fully funded required':
  funding=(offer.get('funding_or_salary') or '').lower()
  if ('fully funded' in funding or 'full scholarship' in funding or 'full tuition' in funding) and offer.get('funding_status')=='confirmed':score+=10;reasons.append('full funding recorded as confirmed')
  else:score-=5;reasons.append('full funding requirement needs verification')
 # Compare costs only for study pathways and only when the periods match.
 if pathway in ('study','scholarship'):
  est=int(offer.get('estimated_cost_kes') or 0);confirmed=int(offer.get('confirmed_funding_kes') or 0)
  applicant_comfort=int(applicant.get('budget_comfort_kes') or 0);applicant_max=int(applicant.get('budget_max_kes') or 0)
  if est>0 and offer.get('cost_basis')==budget_basis and (applicant_comfort or applicant_max):
   net_cost=max(0,est-(confirmed if offer.get('funding_status')=='confirmed' else 0));max_budget=applicant_max or applicant_comfort
   if net_cost<=applicant_comfort and applicant_comfort>0:
    budget_fit='within_budget';score+=10;reasons.append('estimated net cost is within comfortable budget')
   elif net_cost<=max_budget:
    budget_fit='stretch';score+=5;reasons.append('estimated net cost is above preferred budget but within maximum')
   else:
    budget_fit='over_budget';score-=20;reasons.append('estimated net cost exceeds stated maximum budget; owner confirmation required')
   if offer.get('funding_status')=='unconfirmed':reasons.append('additional funding is unconfirmed and was not deducted')
   if offer.get('funding_status')=='confirmed' and confirmed:reasons.append('confirmed funding deducted from estimated cost')
  elif est>0 and offer.get('cost_basis')!=budget_basis:
   budget_fit='period_mismatch';reasons.append('cost and applicant budget use different periods; manual comparison required')
  elif est<=0:
   budget_fit='cost_unknown';reasons.append('opportunity cost not supplied; affordability must be checked')
  else:
   budget_fit='budget_unspecified';reasons.append('applicant budget not supplied')
 if applicant.get('grade_or_result'):reasons.append('grade/result requires manual eligibility check')
 return max(0,min(score,100)),'; '.join(reasons),budget_fit,net_cost,budget_basis

def global_safe_feed_url(url):
 parsed=urlparse(url or '')
 if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password:return False
 try:
  addresses=socket.getaddrinfo(parsed.hostname,443,type=socket.SOCK_STREAM)
  for item in addresses:
   ip=ipaddress.ip_address(item[4][0])
   if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:return False
 except Exception:return False
 return True

class _DiscoveryLinkParser(HTMLParser):
 def __init__(self):
  super().__init__(); self.items=[]; self._href=''; self._parts=[]; self._inside=False
 def handle_starttag(self,tag,attrs):
  if tag.lower()=='a':
   attrs=dict(attrs); self._href=attrs.get('href',''); self._parts=[]; self._inside=True
 def handle_data(self,data):
  if self._inside:self._parts.append(data)
 def handle_endtag(self,tag):
  if tag.lower()=='a' and self._inside:
   label=' '.join(' '.join(self._parts).split())
   if self._href:self.items.append((self._href,label))
   self._href='';self._parts=[];self._inside=False

def global_extract_deadline(value):
 text=unescape(re.sub(r'<[^>]+>', ' ', str(value or '')))
 text=' '.join(text.split())
 date_pattern=r'(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s*,?\s*\d{4}|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4})'
 pattern=re.compile(r'(?:deadline|closing date|application deadline|apply by|applications close|closes on|closing on|last date to apply)\s*[:\-]?\s*('+date_pattern+')',re.I)
 formats=('%Y-%m-%d','%d/%m/%Y','%d-%m-%Y','%d %B %Y','%d %b %Y','%B %d, %Y','%b %d, %Y','%B %d %Y','%b %d %Y')
 for match in pattern.finditer(text):
  candidate=match.group(1).strip().replace(',', '')
  for fmt in formats:
   try:return datetime.strptime(candidate,fmt).date().isoformat()
   except ValueError:continue
 return ''

def global_fetch_feed(feed):
 url=feed['feed_url']
 if not global_safe_feed_url(url):raise ValueError('Source URL must be a public HTTPS address.')
 class SafeRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self,req,fp,code,msg,headers,newurl):
   absolute=urljoin(req.full_url,newurl)
   if not global_safe_feed_url(absolute):raise urllib.error.HTTPError(absolute,code,'Unsafe redirect blocked',headers,fp)
   return super().redirect_request(req,fp,code,msg,headers,absolute)
 opener=urllib.request.build_opener(SafeRedirect())
 req=urllib.request.Request(url,headers={'User-Agent':'KenyaSchools-GlobalOpportunities/2.0 (+https://kenyanschools.co.ke)','Accept':'application/rss+xml, application/atom+xml, application/xml, text/xml, text/html;q=0.9,*/*;q=0.5'})
 with opener.open(req,timeout=18) as response:
  data=response.read(2_000_000)
  http_status=getattr(response,'status',200)
 if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
  # HTML pages often begin with a doctype; XML entities are rejected below.
  is_html=b'<html' in data[:1200].lower() or b'<!doctype html' in data[:1200].lower()
  if not is_html:raise ValueError('XML document types and entities are not accepted.')
 items=[]
 try:
  root=ET.fromstring(data)
  for node in root.findall('.//item')[:60]:
   def txt(tag):return (node.findtext(tag) or '').strip()
   items.append({'title':txt('title'),'link':urljoin(url,txt('link')),'guid':txt('guid') or txt('link') or txt('title'),'description':re.sub(r'<[^>]+>',' ',txt('description'))[:1600],'published':txt('pubDate')})
  if not items:
   ns={'a':'http://www.w3.org/2005/Atom'}
   for node in root.findall('.//a:entry',ns)[:60]:
    title=node.findtext('a:title',default='',namespaces=ns); summary=node.findtext('a:summary',default='',namespaces=ns) or node.findtext('a:content',default='',namespaces=ns)
    link_node=node.find('a:link',ns); link=link_node.get('href','') if link_node is not None else ''
    guid=node.findtext('a:id',default='',namespaces=ns) or link
    pub=node.findtext('a:published',default='',namespaces=ns) or node.findtext('a:updated',default='',namespaces=ns)
    items.append({'title':title.strip(),'link':urljoin(url,link.strip()),'guid':guid.strip() or link.strip(),'description':re.sub(r'<[^>]+>',' ',summary)[:1600],'published':pub.strip()})
 except ET.ParseError:
  pass
 if items:return items[:60],http_status
 # Some official universities, government portals and employers publish notices as web pages, not feeds.
 parser=_DiscoveryLinkParser(); parser.feed(data.decode('utf-8','replace'))
 signals=re.compile(r'(scholarship|scholarships|fellowship|grant|funding|admission|apply|application|vacanc|career|job|recruit|graduate|programme|program|intake|internship|studentship)',re.I)
 for href,label in parser.items:
  absolute=urljoin(url,href)
  if not label or not signals.search(label+' '+absolute):continue
  if not absolute.startswith('https://') or absolute.rstrip('/')==url.rstrip('/'):continue
  items.append({'title':label[:180],'link':absolute,'guid':absolute,'description':'Discovered on an administrator-configured official source page. Open the source and verify the full requirements, eligibility and deadline before publication.','published':''})
  if len(items)>=60:break
 return items,http_status

def global_run_feed_sources():
 with conn() as c:feeds=[dict(r) for r in c.execute('SELECT * FROM global_feed_sources WHERE active=1 ORDER BY id').fetchall()]
 imported=checked=errors=0
 for feed in feeds:
  checked+=1; stamp=now(); count=0; err=''
  try:
   entries,http_status=global_fetch_feed(feed)
   for item in entries:
    title=safe(item['title'],180); link=safe_url(item['link']); guid=safe(item['guid'],500)
    if not title or not link.startswith('https://') or not guid:continue
    summary=safe(item['description'],1600) or 'Imported from an administrator-configured source. Review the official listing and eligibility before publication.'
    deadline=global_extract_deadline(title+' '+summary)
    with conn() as c:
     exists=c.execute("""SELECT 1 FROM global_opportunities
      WHERE (source_feed_id=? AND source_guid=?)
         OR (COALESCE(official_url,'')<>'' AND lower(official_url)=lower(?))
         OR (lower(title)=lower(?) AND lower(country)=lower(?) AND lower(provider_name)=lower(?))
      LIMIT 1""",(feed['id'],guid,link,title,feed['country'],feed['source_name'])).fetchone()
     if exists:continue
     c.execute('''INSERT INTO global_opportunities(source_feed_id,source_guid,source_url,external_published_at,provider_name,title,opportunity_type,country,institution_or_employer,eligibility_summary,deadline,official_url,summary,status,created_at,updated_at)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?)''',(feed['id'],guid,link,item['published'],feed['source_name'],title,feed['opportunity_type'],feed['country'],feed['source_name'],'Imported feed item — administrator must verify eligibility and details.',deadline,link,summary,stamp,stamp))
     count+=1;imported+=1
  except Exception as exc:
   err=safe(str(exc),500);errors+=1;log_error(exc,'global-feed-'+str(feed['id']))
   http_status=getattr(exc,'code',0) or 0
  with conn() as c:
   c.execute("UPDATE global_feed_sources SET last_checked_at=?,last_success_at=CASE WHEN ?='' THEN ? ELSE last_success_at END,last_error=?,items_imported=items_imported+?,failure_streak=CASE WHEN ?='' THEN 0 ELSE failure_streak+1 END,last_error_at=CASE WHEN ?='' THEN last_error_at ELSE ? END,last_item_seen_at=CASE WHEN ?>0 THEN ? ELSE last_item_seen_at END,last_http_status=? WHERE id=?",(stamp,err,stamp,err,count,err,err,stamp,count,stamp,int(http_status or 0),feed['id']))
 return checked,imported,errors

def global_run_matching():
 flags=global_service_flags()
 if not flags.get('plans_active') and not flags.get('employment_active'):return 0
 stamp=now(); created=0
 with conn() as c:
  applicants=[dict(r) for r in c.execute("SELECT * FROM global_applicant_intakes WHERE monitoring_status='active' AND monitoring_ends_at>? AND (payment_state='confirmed' OR pathway='employment')",(stamp,)).fetchall()]
  offers=[dict(r) for r in c.execute("SELECT * FROM global_opportunities WHERE status='verified' AND (deadline='' OR deadline IS NULL OR date(deadline)>=date('now'))").fetchall()]
  for applicant in applicants:
   if applicant.get('pathway') in ('study','scholarship') and (not flags.get('study_active') or not flags.get('plans_active')):continue
   if applicant.get('pathway')=='employment' and not flags.get('employment_active'):continue
   for offer in offers:
    score,reason,budget_fit,net_cost,budget_basis=global_match_score(applicant,offer)
    if score<60:continue
    cur=c.execute("INSERT OR IGNORE INTO global_matches(applicant_id,opportunity_id,match_score,match_reason,budget_fit,net_cost_kes,budget_basis,status,created_at,reviewed_at,notified_at) VALUES(?,?,?,?,?,?,?, 'released',?,?,?)",(applicant['id'],offer['id'],score,reason,budget_fit,net_cost,budget_basis,stamp,stamp,stamp))
    match_id=cur.lastrowid if cur.rowcount else None
    if cur.rowcount:created+=1
    else:
     existing=c.execute('SELECT id,status FROM global_matches WHERE applicant_id=? AND opportunity_id=?',(applicant['id'],offer['id'])).fetchone()
     if existing and existing['status']=='pending_review':
      match_id=existing['id']
      c.execute("UPDATE global_matches SET status='released',reviewed_at=?,notified_at=? WHERE id=?",(stamp,stamp,match_id))
    if match_id and not c.execute("SELECT 1 FROM global_notifications WHERE applicant_id=? AND match_id=? AND channel='dashboard' LIMIT 1",(applicant['id'],match_id)).fetchone():
     c.execute("INSERT INTO global_notifications(applicant_id,match_id,channel,status,recipient,subject,detail,created_at) VALUES(?,?, 'dashboard','available',?,?,?,?)",(applicant['id'],match_id,applicant.get('email',''),'A potential opportunity match is ready',offer['title'],stamp))
   c.execute('UPDATE global_applicant_intakes SET last_match_check_at=? WHERE id=?',(stamp,applicant['id']))
 return created

def global_expire_opportunities():
 with conn() as c:
  cur=c.execute("UPDATE global_opportunities SET status='expired',updated_at=? WHERE status='verified' AND COALESCE(deadline,'')<>'' AND date(deadline)<date('now')",(now(),))
  return cur.rowcount

def global_automation_tick(force=False,run_type='scheduled'):
 with conn() as c:
  last=c.execute('SELECT started_at FROM global_engine_runs ORDER BY id DESC LIMIT 1').fetchone()
 if not force and last:
  try:
   mins=max(15,int(global_setting('global_engine_interval_minutes','60'))); last_dt=datetime.fromisoformat(last['started_at'])
   if (datetime.now(timezone.utc)-last_dt).total_seconds()<mins*60:return {'skipped':True}
  except Exception:pass
 started=now(); checked=imported=matches=errors=expired=0
 with conn() as c:cur=c.execute("INSERT INTO global_engine_runs(run_type,status,started_at) VALUES(?,'running',?)",(run_type,started)); run_id=cur.lastrowid
 try:
  checked,imported,errors=global_run_feed_sources(); expired=global_expire_opportunities(); matches=global_run_matching()
  summary=f'{checked} sources checked; {imported} new draft items; {matches} potential matches; {expired} expired offers marked; {errors} source errors.'
  with conn() as c:c.execute("UPDATE global_engine_runs SET status='completed',feeds_checked=?,items_imported=?,matches_created=?,errors_count=?,summary=?,finished_at=? WHERE id=?",(checked,imported,matches,errors,summary,now(),run_id))
  global_audit('automation_engine_run','engine',run_id,summary)
  return {'run_id':run_id,'feeds_checked':checked,'items_imported':imported,'matches_created':matches,'expired':expired,'errors':errors,'summary':summary}
 except Exception as exc:
  log_error(exc,'global-engine-run')
  with conn() as c:c.execute("UPDATE global_engine_runs SET status='failed',errors_count=1,summary=?,finished_at=? WHERE id=?",(safe(str(exc),500),now(),run_id))
  return {'run_id':run_id,'error':safe(str(exc),500)}

@app.get('/my-opportunities/welcome')
def global_account_welcome():
 return page('global-account-welcome',reference=safe(request.args.get('ref'),40),accountId=session.get('global_new_account_id',''),robots='noindex,nofollow',metaTitle='Your Global Opportunities Account')

@app.route('/my-opportunities/login',methods=['GET','POST'])
@limiter.limit('8 per 15 minutes',methods=['POST'])
def global_applicant_login():
 if request.method=='GET':return page('global-account-login',error='',robots='noindex,nofollow',metaTitle='Applicant Sign In')
 account_id=safe(request.form.get('account_id'),40).upper(); password=request.form.get('password') or ''; applicant=global_account_row(account_id)
 if not applicant or not applicant.get('password_hash'):
  return page('global-account-login',error='Account ID or password was not recognised.',robots='noindex,nofollow',metaTitle='Applicant Sign In'),401
 if applicant.get('login_locked_until') and applicant['login_locked_until']>now():return page('global-account-login',error='Sign-in is temporarily locked. Try again later or use account recovery.',robots='noindex,nofollow',metaTitle='Applicant Sign In'),429
 if not global_password_check(password,applicant['password_hash']):
  attempts=int(applicant.get('login_failed_attempts') or 0)+1; lock=(datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat() if attempts>=6 else ''
  with conn() as c:c.execute('UPDATE global_applicant_intakes SET login_failed_attempts=?,login_locked_until=? WHERE id=?',(attempts,lock,applicant['id']))
  return page('global-account-login',error='Account ID or password was not recognised.',robots='noindex,nofollow',metaTitle='Applicant Sign In'),401
 with conn() as c:c.execute('UPDATE global_applicant_intakes SET login_failed_attempts=0,login_locked_until=\'\' WHERE id=?',(applicant['id'],))
 session.clear();session['global_applicant_id']=applicant['id'];session['globalApplicantCSRF']=secrets.token_urlsafe(32)
 global_audit('applicant_account_login','applicant',applicant['id'],account_id)
 return redirect('/my-opportunities/dashboard')

@app.get('/my-opportunities/dashboard')
def global_applicant_dashboard():
 applicant=current_global_applicant()
 if not applicant:return redirect('/my-opportunities/login')
 try:applicant['countries']=json.loads(applicant.get('preferred_countries_json') or '[]')
 except Exception:applicant['countries']=[]
 with conn() as c:
  matches=[dict(r) for r in c.execute("SELECT m.*,o.title,o.country,o.opportunity_type,o.institution_or_employer,o.programme_or_role,o.eligibility_summary,o.deadline,o.official_url,o.summary,o.estimated_cost_kes,o.cost_basis,o.confirmed_funding_kes,o.funding_status FROM global_matches m JOIN global_opportunities o ON o.id=m.opportunity_id WHERE m.applicant_id=? AND m.status='released' ORDER BY m.match_score DESC,m.created_at DESC",(applicant['id'],)).fetchall()]
  payments=[dict(r) for r in c.execute('SELECT * FROM global_payment_requests WHERE applicant_id=? ORDER BY id DESC LIMIT 8',(applicant['id'],)).fetchall()]
  notifications=[dict(r) for r in c.execute('SELECT * FROM global_notifications WHERE applicant_id=? ORDER BY id DESC LIMIT 15',(applicant['id'],)).fetchall()]
  applications=[dict(r) for r in c.execute('SELECT * FROM global_application_requests WHERE applicant_id=? ORDER BY id DESC',(applicant['id'],)).fetchall()]
  used_match_ids={r['match_id'] for r in applications}
  pending=c.execute("SELECT COUNT(*) FROM global_matches WHERE applicant_id=? AND status='pending_review'",(applicant['id'],)).fetchone()[0]
 return page('global-account-dashboard',applicant=applicant,matches=matches,payments=payments,notifications=notifications,applications=applications,usedMatchIds=used_match_ids,pendingMatches=pending,monitoringExpired=bool(applicant.get('monitoring_ends_at') and applicant.get('monitoring_ends_at')<=now()),plans=global_plan_catalog(),destinations=GLOBAL_DESTINATIONS,flags=global_service_flags(),applicantCSRF=session.get('globalApplicantCSRF',''),robots='noindex,nofollow',metaTitle='My Global Opportunities Dashboard')

@app.post('/my-opportunities/profile/countries')
def global_applicant_update_countries():
 applicant=current_global_applicant()
 if not applicant:return redirect('/my-opportunities/login')
 if not global_applicant_csrf_ok():return error_page('Session check failed','Reload your dashboard and try again.',403)
 chosen=[x for x in request.form.getlist('preferred_countries') if x in {d['name'] for d in GLOBAL_DESTINATIONS}]
 if not chosen:return error_page('Choose at least one country','Keep at least one preferred destination in your profile.',400)
 if applicant.get('payment_state')=='confirmed' and applicant.get('plan_code') in GLOBAL_PLANS and int(applicant.get('credits_used') or 0)<int(applicant.get('credits_total') or 0) and applicant.get('monitoring_ends_at','')>now() and len(chosen)>GLOBAL_PLANS[applicant['plan_code']]['countries']:
  return error_page('Your current plan has a country limit','Choose fewer countries or wait until your current credits or monitoring period end before switching to a wider plan.',400)
 with conn() as c:c.execute('UPDATE global_applicant_intakes SET preferred_countries_json=?,updated_at=? WHERE id=?',(json.dumps(chosen,ensure_ascii=False),now(),applicant['id']))
 global_audit('applicant_country_preferences_updated','applicant',applicant['id'],', '.join(chosen))
 return redirect('/my-opportunities/dashboard')

@app.post('/my-opportunities/matches/<int:match_id>/request')
def global_applicant_request_application(match_id):
 applicant=current_global_applicant()
 if not applicant:return redirect('/my-opportunities/login')
 if not global_applicant_csrf_ok():return error_page('Session check failed','Reload your dashboard and try again.',403)
 if applicant.get('pathway') not in ('study','scholarship') or applicant.get('payment_state')!='confirmed' or applicant.get('monitoring_status')!='active' or applicant.get('monitoring_ends_at','')<=now():return error_page('Application support unavailable','Application support credits are available only on an active study or scholarship plan.',403)
 with conn() as c:
  match=c.execute("SELECT * FROM global_matches WHERE id=? AND applicant_id=? AND status='released'",(match_id,applicant['id'])).fetchone()
  if not match:return error_page('Match unavailable','This opportunity is no longer available in your account.',404)
  if int(applicant.get('credits_used') or 0)>=int(applicant.get('credits_total') or 0):return error_page('No application credits remaining','Request a new five-credit package from your dashboard.',403)
  ref=global_intake_reference('APP')
  try:c.execute("INSERT INTO global_application_requests(applicant_id,match_id,request_reference,status,created_at,updated_at) VALUES(?,?,?,'received',?,?)",(applicant['id'],match_id,ref,now(),now()))
  except sqlite3.IntegrityError:return error_page('Already requested','You have already requested assistance for this opportunity.',409)
  c.execute('UPDATE global_applicant_intakes SET credits_used=credits_used+1 WHERE id=?',(applicant['id'],))
 global_audit('application_assistance_requested','application_request',None,ref)
 return redirect('/my-opportunities/dashboard?application='+quote_plus(ref))

@app.post('/my-opportunities/logout')
def global_applicant_logout():
 if safe(session.get('globalApplicantCSRF'),120)!=safe(request.form.get('_applicant_csrf'),120):return error_page('Session check failed','Reload your dashboard and try again.',403)
 session.pop('global_applicant_id',None);session.pop('globalApplicantCSRF',None);return redirect('/my-opportunities/login')

@app.route('/my-opportunities/forgot',methods=['GET','POST'])
@limiter.limit('5 per hour',methods=['POST'])
def global_applicant_forgot():
 if request.method=='GET':return page('global-account-forgot',stage='account',error='',robots='noindex,nofollow',metaTitle='Recover Global Opportunities Account')
 account_id=safe(request.form.get('account_id'),40).upper(); applicant=global_account_row(account_id)
 if not applicant:return page('global-account-forgot',stage='account',error='We could not verify those details.',robots='noindex,nofollow',metaTitle='Recover Account'),404
 if applicant.get('recovery_locked_until') and applicant['recovery_locked_until']>now():return page('global-account-forgot',stage='account',error='Recovery is temporarily locked. Contact the site administrator.',robots='noindex,nofollow',metaTitle='Recover Account'),429
 session['global_recovery_applicant_id']=applicant['id']
 return page('global-account-forgot',stage='question',question=applicant.get('security_question',''),error='',robots='noindex,nofollow',metaTitle='Recover Account')

@app.post('/my-opportunities/forgot/verify')
@limiter.limit('5 per hour')
def global_applicant_forgot_verify():
 aid=session.get('global_recovery_applicant_id'); answer=safe(request.form.get('security_answer'),180).casefold()
 with conn() as c:applicant=c.execute('SELECT * FROM global_applicant_intakes WHERE id=?',(aid,)).fetchone() if aid else None
 if not applicant:return redirect('/my-opportunities/forgot')
 if applicant['recovery_locked_until'] and applicant['recovery_locked_until']>now():return page('global-account-forgot',stage='question',question=applicant['security_question'],error='Recovery is temporarily locked.',robots='noindex,nofollow'),429
 good=bool(applicant['security_answer_hash']) and global_security_answer_check(answer,applicant['security_answer_hash'])
 if not good:
  attempts=int(applicant['recovery_failed_attempts'] or 0)+1;lock=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat() if attempts>=5 else ''
  with conn() as c:c.execute('UPDATE global_applicant_intakes SET recovery_failed_attempts=?,recovery_locked_until=? WHERE id=?',(attempts,lock,aid))
  return page('global-account-forgot',stage='question',question=applicant['security_question'],error='The answer did not match. Try again or contact the administrator.',robots='noindex,nofollow'),401
 with conn() as c:c.execute('UPDATE global_applicant_intakes SET recovery_failed_attempts=0,recovery_locked_until=\'\' WHERE id=?',(aid,))
 token=global_issue_recovery_token(aid,'security_question',20);session.pop('global_recovery_applicant_id',None)
 return redirect('/my-opportunities/reset/'+quote_plus(token))

@app.get('/my-opportunities/reset/<token>')
def global_applicant_reset_form(token):
 with conn() as c:row=c.execute('SELECT applicant_id FROM global_recovery_tokens WHERE token_hash=? AND purpose IN (\'security_question\',\'admin\') AND used_at=\'\' AND expires_at>?',(global_account_hash(token),now())).fetchone()
 if not row:return error_page('Recovery link expired','Start account recovery again or request a new administrator recovery code.',400)
 return page('global-account-reset',token=token,error='',robots='noindex,nofollow',metaTitle='Set a New Password')

@app.post('/my-opportunities/reset/<token>')
@limiter.limit('6 per hour')
def global_applicant_reset_password(token):
 password=request.form.get('password') or '';confirm=request.form.get('password_confirm') or ''
 if not global_password_valid(password) or password!=confirm:return page('global-account-reset',token=token,error='Use at least 12 characters and enter the same password twice.',robots='noindex,nofollow'),400
 with conn() as c:row=c.execute('SELECT * FROM global_recovery_tokens WHERE token_hash=? AND used_at=\'\' AND expires_at>?',(global_account_hash(token),now())).fetchone()
 if not row:return error_page('Recovery link expired','Start account recovery again.',400)
 with conn() as c:
  c.execute('UPDATE global_applicant_intakes SET password_hash=?,admin_recovery_hash=\'\',admin_recovery_expires_at=\'\',login_failed_attempts=0,login_locked_until=\'\' WHERE id=?',(global_password_hash(password),row['applicant_id']))
  c.execute('UPDATE global_recovery_tokens SET used_at=? WHERE id=?',(now(),row['id']))
 global_audit('applicant_password_reset','applicant',row['applicant_id'],row['purpose'])
 return redirect('/my-opportunities/login?reset=1')

@app.route('/my-opportunities/admin-recovery',methods=['GET','POST'])
@limiter.limit('5 per hour',methods=['POST'])
def global_applicant_admin_recovery():
 if request.method=='GET':return page('global-account-admin-recovery',error='',robots='noindex,nofollow',metaTitle='Administrator Recovery Code')
 account_id=safe(request.form.get('account_id'),40).upper();code=safe(request.form.get('recovery_code'),40);password=request.form.get('password') or '';confirm=request.form.get('password_confirm') or ''
 applicant=global_account_row(account_id)
 if not applicant or not applicant.get('admin_recovery_hash') or applicant.get('admin_recovery_expires_at','')<now() or not hmac.compare_digest(global_account_hash(code),applicant.get('admin_recovery_hash','')):return page('global-account-admin-recovery',error='The account ID or recovery code is invalid or expired.',robots='noindex,nofollow'),400
 if not global_password_valid(password) or password!=confirm:return page('global-account-admin-recovery',error='Use at least 12 characters and enter the same password twice.',robots='noindex,nofollow'),400
 with conn() as c:c.execute("UPDATE global_applicant_intakes SET password_hash=?,admin_recovery_hash='',admin_recovery_expires_at='',login_failed_attempts=0,login_locked_until='' WHERE id=?",(global_password_hash(password),applicant['id']))
 global_audit('applicant_password_reset','applicant',applicant['id'],'administrator-issued recovery code')
 return redirect('/my-opportunities/login?reset=1')

@app.post('/my-opportunities/payments/request')
def global_applicant_payment_request():
 applicant=current_global_applicant()
 if not applicant:return redirect('/my-opportunities/login')
 if not global_applicant_csrf_ok():return error_page('Session check failed','Reload your dashboard and try again.',403)
 plan=safe(request.form.get('plan_code'),20);flags=global_service_flags()
 first_activation=applicant.get('monitoring_status')=='awaiting_payment' and bool(applicant.get('admin_approved_at'))
 renewal=applicant.get('monitoring_status')=='active' and applicant.get('payment_state')=='confirmed' and (int(applicant.get('credits_used') or 0)>=int(applicant.get('credits_total') or 0) or applicant.get('monitoring_ends_at','')<=now())
 if plan not in GLOBAL_PLANS or not flags.get('plans_active') or not flags.get('study_active') or applicant.get('pathway') not in ('study','scholarship') or not (first_activation or renewal):
  return error_page('Plan activation unavailable','Your profile must be approved, or your current application credits must be used, before requesting another plan.',403)
 try:chosen=json.loads(applicant.get('preferred_countries_json') or '[]')
 except Exception:chosen=[]
 if len(chosen)>GLOBAL_PLANS[plan]['countries']:return error_page('Country selection exceeds this plan','Update your country preferences or choose a wider plan.',400)
 amount=int(global_setting('global_plan_'+plan+'_price',str(GLOBAL_PLANS[plan]['price'])))
 with conn() as c:
  existing=c.execute("SELECT request_reference FROM global_payment_requests WHERE applicant_id=? AND status IN ('requested','submitted') ORDER BY id DESC LIMIT 1",(applicant['id'],)).fetchone()
  if existing:return redirect('/my-opportunities/dashboard?payment='+quote_plus(existing['request_reference']))
 ref=global_intake_reference('PAY')
 with conn() as c:
  c.execute("INSERT INTO global_payment_requests(applicant_id,request_reference,plan_code,amount_kes,status,created_at) VALUES(?,?,?,?, 'requested',?)",(applicant['id'],ref,plan,amount,now()))
  c.execute("UPDATE global_applicant_intakes SET payment_state='requested',plan_code=? WHERE id=?",(plan,applicant['id']))
 global_audit('global_payment_request_created','payment',None,ref+' · '+str(amount))
 return redirect('/my-opportunities/dashboard?payment='+quote_plus(ref))

@app.post('/my-opportunities/payments/<int:payment_id>/submit-reference')
def global_applicant_payment_reference(payment_id):
 applicant=current_global_applicant()
 if not applicant:return redirect('/my-opportunities/login')
 if not global_applicant_csrf_ok():return error_page('Session check failed','Reload your dashboard and try again.',403)
 ref=safe(request.form.get('submitted_reference'),100);note=safe(request.form.get('applicant_note'),300)
 if len(ref)<4:return error_page('Enter your payment reference','Enter the transaction reference supplied by your payment provider.',400)
 with conn() as c:
  cur=c.execute("UPDATE global_payment_requests SET submitted_reference=?,applicant_note=?,status='submitted',submitted_at=? WHERE id=? AND applicant_id=? AND status IN ('requested','submitted')",(ref,note,now(),payment_id,applicant['id']))
  if not cur.rowcount:return error_page('Payment request unavailable','This payment request cannot be updated.',404)
 return redirect('/my-opportunities/dashboard?payment=submitted')

@app.post('/admin/global-opportunities/pricing')
def admin_global_pricing_save():
 r=admin_guard()
 if r:return r
 values={}
 for key,field,default in [('global_plan_basic_price','basic_price',600),('global_plan_vip_price','vip_price',1500),('global_plan_vvip_price','vvip_price',2500)]:
  try:values[key]=str(max(0,min(50000,int(request.form.get(field,default)))))
  except Exception:return error_page('Invalid plan price','Enter valid whole-number prices in Kenyan shillings.',400)
 try:values['global_monitoring_days']=str(max(30,min(365,int(request.form.get('monitoring_days','180')))));values['global_engine_interval_minutes']=str(max(15,min(1440,int(request.form.get('engine_interval','60')))))
 except Exception:return error_page('Invalid schedule','Enter valid monitoring days and engine interval.',400)
 with conn() as c:
  for key,value in values.items():c.execute('INSERT INTO site_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
 global_audit('global_pricing_settings_updated','settings',None,json.dumps(values))
 return redirect('/admin/global-opportunities#settings')

@app.post('/admin/global-opportunities/partner-pricing')
def admin_global_partner_pricing_save():
 r=admin_guard()
 if r:return r
 values={}
 for key,field,default in [('global_partner_institution_fee','institution_fee',30000),('global_partner_sponsor_fee','sponsor_fee',25000),('global_partner_employer_fee','employer_fee',35000),('global_partner_licensed_agency_fee','licensed_agency_fee',50000)]:
  try: values[key]=str(max(0,min(1000000,int(request.form.get(field,default)))) )
  except Exception:return error_page('Invalid partner fee','Enter whole-number fees in Kenyan shillings.',400)
 with conn() as c:
  for key,value in values.items(): c.execute('INSERT INTO site_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,value))
 global_audit('partner_membership_pricing_updated','settings',None,json.dumps(values))
 return redirect('/admin/global-opportunities#settings')

@app.post('/admin/global-opportunities/applications/<int:request_id>/status')
def admin_global_application_status(request_id):
 r=admin_guard()
 if r:return r
 status=safe(request.form.get('status'),30);note=safe(request.form.get('admin_note'),500)
 if status not in ('received','reviewing','contacted','completed','declined'):return error_page('Invalid application request status','Choose a valid status.',400)
 with conn() as c:
  existing=c.execute('SELECT applicant_id,status FROM global_application_requests WHERE id=?',(request_id,)).fetchone()
  if not existing:return error_page('Request not found','This application assistance request does not exist.',404)
  cur=c.execute('UPDATE global_application_requests SET status=?,admin_note=?,updated_at=? WHERE id=?',(status,note,now(),request_id))
  if existing['status']!='declined' and status=='declined':c.execute('UPDATE global_applicant_intakes SET credits_used=MAX(0,credits_used-1) WHERE id=?',(existing['applicant_id'],))
  elif existing['status']=='declined' and status!='declined':c.execute('UPDATE global_applicant_intakes SET credits_used=credits_used+1 WHERE id=?',(existing['applicant_id'],))
 global_audit('application_assistance_status_changed','application_request',request_id,status)
 return redirect('/admin/global-opportunities#applications')

@app.get('/about')
def about():return page('about')
@app.get('/help')
def help_centre():return page('help',metaTitle='Help Centre | Kenya Schools',metaDescription='Simple guidance for searching institutions, understanding profiles, submitting reviews and contacting Kenya Schools.')
@app.get('/contact')
def contact():return page('contact',sent=request.args.get('sent')=='1',prefillSubject=safe(request.args.get('subject'),160))
@app.post('/contact')
@limiter.limit('8 per hour')
def contact_post():
 if safe(request.form.get('website_confirm'),150):return redirect('/contact?sent=1')
 name=safe(request.form.get('name'),120); message=safe(request.form.get('message'),2500)
 if not name or len(message)<8:return error_page('Complete your message','Enter your name and a message of at least 8 characters.')
 with conn() as c:
  cur=c.execute('INSERT INTO contact_messages(name,email,phone,subject,message,status,created_at) VALUES(?,?,?,?,?,?,?)',(name,safe(request.form.get('email'),160),safe(request.form.get('phone'),60),safe(request.form.get('subject'),160),message,'new',now()))
  token=issue_message_access(c,'contact',cur.lastrowid)
 audit('contact_message_received','contact',None,name)
 return redirect('/conversation/'+token)

@app.get('/conversation/<token>')
def public_conversation(token):
 digest=sha256(safe(token,160).encode()).hexdigest()
 with conn() as c:
  access=c.execute('SELECT message_type,message_id FROM message_access WHERE token_hash=?',(digest,)).fetchone()
  if not access:abort(404)
  kind=access['message_type']; mid=access['message_id']
  tables={'enquiry':('enquiries','name','email','phone','message'),'portal':('portal_enquiries','contact_name','email','phone','message'),'contact':('contact_messages','name','email','phone','message')}
  table,ncol,ecol,pcol,mcol=tables[kind]
  source=c.execute(f'SELECT * FROM {table} WHERE id=?',(mid,)).fetchone()
  if not source:abort(404)
  thread=[dict(x) for x in c.execute('SELECT * FROM message_thread_replies WHERE message_type=? AND message_id=? ORDER BY id ASC',(kind,mid)).fetchall()]
 return page('conversation',conversation=dict(source),conversationType=kind,conversationToken=token,conversationThread=thread,metaTitle='Your Kenya Schools Conversation',robots='noindex,nofollow')

@app.post('/conversation/<token>/reply')
@limiter.limit('12 per hour')
def public_conversation_reply(token):
 digest=sha256(safe(token,160).encode()).hexdigest(); reply=safe(request.form.get('reply_text'),2000)
 if len(reply)<2:return error_page('Message too short','Enter a message before sending.')
 with conn() as c:
  access=c.execute('SELECT message_type,message_id FROM message_access WHERE token_hash=?',(digest,)).fetchone()
  if not access:abort(404)
  c.execute('INSERT INTO message_thread_replies(message_type,message_id,sender_type,reply_text,created_at) VALUES(?,?,?,?,?)',(access['message_type'],access['message_id'],'visitor',reply,now()))
 audit('visitor_replied_in_thread',access['message_type'],access['message_id'],'Visitor replied through private conversation link')
 return redirect('/conversation/'+token+'#conversation')

def build_admin_inbox_threads(c, selected_type='', selected_id=0, mark_selected=False):
 specs=[
  ('enquiry',"SELECT e.id,e.name AS sender,e.email,e.phone,e.message,e.created_at,COALESCE(s.name,'Institution enquiry') AS subject FROM enquiries e LEFT JOIN schools s ON s.id=e.school_id WHERE COALESCE(e.deleted_at,'')=''"),
  ('portal',"SELECT id,contact_name AS sender,email,phone,message,created_at,institution AS subject FROM portal_enquiries WHERE COALESCE(deleted_at,'')=''"),
  ('contact',"SELECT id,name AS sender,email,phone,message,created_at,COALESCE(NULLIF(subject,''),'Website message') AS subject FROM contact_messages WHERE COALESCE(deleted_at,'')=''")]
 threads=[]
 reply_map={}
 for reply in c.execute('SELECT * FROM message_thread_replies ORDER BY id ASC').fetchall():
  reply_map.setdefault(f"{reply['message_type']}:{reply['message_id']}",[]).append(dict(reply))
 read_map={f"{row['message_type']}:{row['message_id']}":dict(row) for row in c.execute('SELECT * FROM admin_message_reads').fetchall()}
 for kind,query in specs:
  for raw in c.execute(query).fetchall():
   item=dict(raw); key=f"{kind}:{item['id']}"; replies=reply_map.get(key,[])
   visitor_ids=[int(reply['id']) for reply in replies if reply['sender_type']=='visitor']
   last_visitor_id=max(visitor_ids,default=0)
   read=read_map.get(key)
   unread=(read is None) or last_visitor_id>int((read or {}).get('last_seen_reply_id') or 0)
   latest_reply=replies[-1] if replies else None
   item.update(message_type=kind,kind_label={'enquiry':'Institution enquiry','portal':'School portal request','contact':'Website message'}[kind],replies=replies,unread=unread,last_message=(latest_reply['reply_text'] if latest_reply else item['message']),latest_at=(latest_reply['created_at'] if latest_reply else item['created_at']),last_sender=(latest_reply['sender_type'] if latest_reply else 'visitor'),visitor_last_reply_id=last_visitor_id,notification_key=f"{key}:{last_visitor_id if last_visitor_id else 'initial'}",url=f"/admin/inbox?type={kind}&id={item['id']}")
   threads.append(item)
 threads.sort(key=lambda item:(item.get('latest_at') or '',item['id']),reverse=True)
 if selected_type in ('enquiry','portal','contact') and not selected_id:
  threads=[item for item in threads if item['message_type']==selected_type]
 selected=None
 if selected_type in ('enquiry','portal','contact') and selected_id:
  selected=next((item for item in threads if item['message_type']==selected_type and item['id']==selected_id),None)
 if selected is None and threads: selected=threads[0]
 if selected and mark_selected:
  c.execute("""INSERT INTO admin_message_reads(message_type,message_id,last_seen_reply_id,last_seen_at)
   VALUES(?,?,?,?) ON CONFLICT(message_type,message_id) DO UPDATE SET
   last_seen_reply_id=excluded.last_seen_reply_id,last_seen_at=excluded.last_seen_at""",
   (selected['message_type'],selected['id'],selected['visitor_last_reply_id'],now()))
  selected['unread']=False
  selected_key=f"{selected['message_type']}:{selected['id']}"
  # Update the corresponding list item as well; this page is now viewing it.
  for item in threads:
   if f"{item['message_type']}:{item['id']}"==selected_key:item['unread']=False
 return threads,selected

@app.get('/admin/notifications')
def admin_notifications():
 r=admin_required()
 if r:return r
 with conn() as c: threads,_selected=build_admin_inbox_threads(c)
 unread=[item for item in threads if item['unread']]
 payload={'count':len(unread),'items':[{'key':item['notification_key'],'type':item['message_type'],'id':item['id'],'name':item['sender'],'subject':item['subject'],'snippet':(item['last_message'] or '')[:180],'url':item['url'],'created_at':item['latest_at']} for item in unread[:12]]}
 response=make_response(json.dumps(payload,ensure_ascii=False),200)
 response.headers['Content-Type']='application/json; charset=utf-8'; response.headers['Cache-Control']='no-store, no-cache, must-revalidate, max-age=0'
 return response

@app.post('/admin/messages/reply/<int:reply_id>/edit')
def admin_message_reply_edit(reply_id):
 r=admin_guard()
 if r:return r
 text_value=safe(request.form.get('reply_text'),3000)
 if len(text_value)<2:return error_page('Message too short','Enter a reply containing at least two characters.')
 with conn() as c:
  row=c.execute("SELECT message_type,message_id FROM message_thread_replies WHERE id=? AND sender_type='admin'",(reply_id,)).fetchone()
  if not row:abort(404)
  c.execute("UPDATE message_thread_replies SET reply_text=?,edited_at=? WHERE id=? AND sender_type='admin'",(text_value,now(),reply_id))
 kind=row['message_type']; mid=row['message_id']
 audit('inbox_admin_reply_edited',kind,mid,'Administrator edited a previously sent website reply')
 return redirect(f'/admin/inbox?type={kind}&id={mid}')

@app.post('/admin/messages/reply/<int:reply_id>/delete')
def admin_message_reply_delete(reply_id):
 r=admin_guard()
 if r:return r
 with conn() as c:
  row=c.execute("SELECT message_type,message_id FROM message_thread_replies WHERE id=? AND sender_type='admin'",(reply_id,)).fetchone()
  if not row:abort(404)
  kind=row['message_type']; mid=row['message_id']
  c.execute("DELETE FROM message_thread_replies WHERE id=? AND sender_type='admin'",(reply_id,))
 audit('inbox_admin_reply_deleted',kind,mid,'Administrator deleted one of their own website replies')
 return redirect(f'/admin/inbox?type={kind}&id={mid}')

@app.post('/admin/messages/reply')
def admin_message_reply():
 r=admin_guard()
 if r:return r
 message_type=safe(request.form.get('message_type'),20)
 # Accept the former single-channel field for compatibility with bookmarked/admin pages.
 channels=request.form.getlist('channels')
 if not channels and request.form.get('channel'):
  channels=[safe(request.form.get('channel'),20)]
 channels=[value for value in dict.fromkeys(channels) if value in ('website','email','whatsapp')]
 if not channels:channels=['website']
 # Every response is retained in the website conversation, even when one or
 # both external channels are also selected.
 channels=['website']+[value for value in channels if value in ('email','whatsapp')]
 try: message_id=int(request.form.get('message_id','0'))
 except (TypeError,ValueError): message_id=0
 reply_text=safe(request.form.get('reply_text'),3000)
 if message_type not in ('enquiry','portal','contact') or message_id<1 or len(reply_text)<2:
  return error_page('Reply not ready','Choose a valid conversation and enter a message before continuing.')
 tables={'enquiry':('enquiries','name','email','phone','message'), 'portal':('portal_enquiries','contact_name','email','phone','message'), 'contact':('contact_messages','name','email','phone','message')}
 table,name_col,email_col,phone_col,message_col=tables[message_type]
 with conn() as c:
  row=c.execute(f'SELECT id,{name_col} AS sender,{email_col} AS email,{phone_col} AS phone,{message_col} AS original_message FROM {table} WHERE id=?',(message_id,)).fetchone()
  if not row: abort(404)
  destinations=[]
  for channel in channels:
   if channel=='email':
    recipient=safe(row['email'],200)
    if not recipient:return error_page('No email address','This conversation does not contain an email address. Remove Email from the selected channels or update the contact details.')
    subject='Re: Kenya Schools message'
    if message_type=='contact':subject='Re: '+safe(request.form.get('subject') or 'Your message to Kenya Schools',160)
    destination='mailto:'+recipient+'?subject='+quote_plus(subject)+'&body='+quote_plus(reply_text)
    destinations.append({'channel':'Email','recipient':recipient,'url':destination})
   elif channel=='whatsapp':
    recipient=safe(row['phone'],200); digits=normalise_whatsapp(recipient)
    if not digits:return error_page('Invalid phone number','This conversation does not contain a valid WhatsApp number. Remove WhatsApp from the selected channels or update the contact details.')
    destination='https://wa.me/'+digits+'?text='+quote_plus(reply_text)
    destinations.append({'channel':'WhatsApp','recipient':recipient,'url':destination})
  duplicate=c.execute("SELECT id FROM message_thread_replies WHERE message_type=? AND message_id=? AND sender_type='admin' AND reply_text=? AND created_at>=? ORDER BY id DESC LIMIT 1",(message_type,message_id,reply_text,(datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat())).fetchone()
  if not duplicate:
   c.execute('INSERT INTO message_thread_replies(message_type,message_id,sender_type,reply_text,created_at) VALUES(?,?,?,?,?)',(message_type,message_id,'admin',reply_text,now()))
  for destination in destinations:
   c.execute('INSERT INTO message_replies(message_type,message_id,channel,recipient,reply_text,created_at) VALUES(?,?,?,?,?,?)',(message_type,message_id,destination['channel'].lower(),destination['recipient'],reply_text,now()))
 audit('inbox_reply_multi_channel',message_type,message_id,'Website thread saved; external drafts prepared: '+(', '.join(item['channel'] for item in destinations) or 'none'))
 if not destinations:return redirect(f'/admin/inbox?type={message_type}&id={message_id}')
 return render_template('admin-reply-dispatch.html',destinations=destinations,replyText=reply_text,metaTitle='Send Kenya Schools Reply',robots='noindex,nofollow')

@app.post('/admin/messages/<message_type>/<int:message_id>/delete')
def admin_message_delete(message_type,message_id):
 r=admin_guard()
 if r:return r
 tables={'enquiry':'enquiries','portal':'portal_enquiries','contact':'contact_messages'}
 if message_type not in tables:abort(404)
 table=tables[message_type]
 with conn() as c:
  cur=c.execute(f'UPDATE {table} SET deleted_at=? WHERE id=?',(now(),message_id))
  if not cur.rowcount:abort(404)
 audit('inbox_item_archived',message_type,message_id,'Soft-deleted from active inbox; retained in database')
 return redirect('/admin/inbox')

@app.post('/admin/messages/<message_type>/<int:message_id>/restore')
def admin_message_restore(message_type,message_id):
 r=admin_guard()
 if r:return r
 tables={'enquiry':'enquiries','portal':'portal_enquiries','contact':'contact_messages'}
 if message_type not in tables:abort(404)
 table=tables[message_type]
 with conn() as c:
  cur=c.execute(f"UPDATE {table} SET deleted_at='' WHERE id=?",(message_id,))
  if not cur.rowcount:abort(404)
 audit('inbox_item_restored',message_type,message_id,'Restored to active inbox')
 return redirect('/admin/inbox')

@app.post('/admin/messages/<message_type>/<int:message_id>/purge')
def admin_message_purge(message_type,message_id):
 r=admin_guard()
 if r:return r
 tables={'enquiry':'enquiries','portal':'portal_enquiries','contact':'contact_messages'}
 if message_type not in tables:abort(404)
 table=tables[message_type]
 with conn() as c:
  row=c.execute(f"SELECT id FROM {table} WHERE id=? AND COALESCE(deleted_at,'')<>''",(message_id,)).fetchone()
  if not row:abort(404)
  c.execute('DELETE FROM message_thread_replies WHERE message_type=? AND message_id=?',(message_type,message_id))
  c.execute('DELETE FROM message_replies WHERE message_type=? AND message_id=?',(message_type,message_id))
  c.execute('DELETE FROM message_access WHERE message_type=? AND message_id=?',(message_type,message_id))
  if message_type=='portal':
   # Keep financial records for audit/accounting even when the conversation is purged.
   c.execute('UPDATE payment_records SET portal_enquiry_id=NULL WHERE portal_enquiry_id=?',(message_id,))
  c.execute(f'DELETE FROM {table} WHERE id=?',(message_id,))
 audit('inbox_item_permanently_deleted',message_type,message_id,'Permanently deleted from archived inbox by administrator')
 return redirect('/admin/archive')

@app.post('/admin/portal/<int:portal_id>/update')
def admin_portal_update(portal_id):
 r=admin_guard()
 if r:return r
 status=safe(request.form.get('portal_status'),30)
 if status not in PORTAL_STATUS:return error_page('Invalid portal stage','Choose a valid development stage.')
 note=safe(request.form.get('progress_note'),1200)
 portal_url=safe_url(request.form.get('portal_url'))
 if status=='completed' and not portal_url:return error_page('Portal link required','Add the final portal URL before marking the project completed.')
 with conn() as c:
  portal=c.execute('SELECT * FROM portal_enquiries WHERE id=?',(portal_id,)).fetchone()
  if not portal:abort(404)
  if status=='awaiting_payment' and portal['portal_status']!='approved':
   return error_page('Approve the project first','Move the request to Project approved before asking for the initial deposit.')
  if status in ('design','development','testing','completed'):
   paid=c.execute("SELECT id FROM payment_records WHERE portal_enquiry_id=? AND purpose='School portal development' AND status='paid' LIMIT 1",(portal_id,)).fetchone()
   if not paid:
    return error_page('Initial deposit not confirmed','Design and development stages unlock only after the administrator confirms the initial deposit and its payment reference.')
  cur=c.execute('UPDATE portal_enquiries SET portal_status=?,progress_note=?,portal_url=?,updated_at=? WHERE id=?',(status,note,portal_url,now(),portal_id))
  if not cur.rowcount:abort(404)
  c.execute('INSERT INTO message_thread_replies(message_type,message_id,sender_type,reply_text,created_at) VALUES(?,?,?,?,?)',('portal',portal_id,'admin',f'Progress update: {PORTAL_STATUS[status]}. '+note,now()))
 audit('portal_progress_updated','portal',portal_id,PORTAL_STATUS[status])
 return redirect('/admin/inbox')

@app.post('/admin/featured/reorder')
def admin_featured_reorder():
 r=admin_guard()
 if r:return r
 try: ids=json.loads(request.form.get('ordered_ids','[]'))
 except Exception: ids=[]
 ids=[int(x) for x in ids if str(x).isdigit()][:100]
 with conn() as c:
  c.execute('UPDATE schools SET manual_featured_rank=0')
  for position,school_id in enumerate(ids,1):
   c.execute("UPDATE schools SET manual_featured_rank=?,updated_at=? WHERE id=? AND status='published'",(position,now(),school_id))
 audit('featured_school_order_updated','school',None,f'{len(ids)} manual featured positions saved')
 return redirect('/admin/featured')

@app.post('/admin/ads/save')
def admin_ad_save():
 r=admin_guard()
 if r:return r
 title=safe(request.form.get('title'),120); subtitle=safe(request.form.get('subtitle'),180); target=safe_url(request.form.get('target_url')); placement=safe(request.form.get('placement'),12)
 if not title or not target or placement not in ('screen1','screen2','screen3','screen4'):
  return error_page('Complete the campaign','Enter a campaign name, valid destination URL and one of the three screen positions.')
 slot='left' if placement=='screen1' else 'right'
 try:
  sort_order=max(0,min(10000,int(request.form.get('sort_order') or 0)))
  starts_at=parse_ad_datetime(request.form.get('starts_at'))
  ends_at=parse_ad_datetime(request.form.get('ends_at'))
 except (TypeError,ValueError) as exc:
  return error_page('Check campaign scheduling',str(exc))
 if starts_at and ends_at and starts_at>ends_at:
  return error_page('Invalid campaign schedule','The end time must be after the start time.')
 try: ad_id=int(request.form.get('ad_id','0'))
 except (TypeError,ValueError): ad_id=0
 active=1 if request.form.get('active')=='1' else 0
 scene_ids=request.form.getlist('scene_id[]')
 scene_titles=request.form.getlist('scene_title[]')
 scene_subtitles=request.form.getlist('scene_subtitle[]')
 scene_targets=request.form.getlist('scene_target_url[]')
 scene_durations=request.form.getlist('scene_duration[]')
 scene_transitions=request.form.getlist('scene_transition[]')
 scene_fonts=request.form.getlist('scene_font[]')
 scene_animations=request.form.getlist('scene_animation[]')
 scene_layouts=request.form.getlist('scene_layout[]')
 scene_positions=request.form.getlist('scene_position[]')
 scene_colors=request.form.getlist('scene_color[]')
 scene_title_sizes=request.form.getlist('scene_title_size[]')
 scene_subtitle_sizes=request.form.getlist('scene_subtitle_size[]')
 scene_backgrounds=request.form.getlist('scene_background[]')
 scene_delays=request.form.getlist('scene_text_delay[]')
 scene_title_x=request.form.getlist('scene_title_x[]')
 scene_title_y=request.form.getlist('scene_title_y[]')
 scene_subtitle_x=request.form.getlist('scene_subtitle_x[]')
 scene_subtitle_y=request.form.getlist('scene_subtitle_y[]')
 scene_qr_urls=request.form.getlist('scene_qr_url[]')
 scene_qr_x=request.form.getlist('scene_qr_x[]')
 scene_qr_y=request.form.getlist('scene_qr_y[]')
 scene_fits=request.form.getlist('scene_media_fit[]')
 scene_media_x=request.form.getlist('scene_media_x[]')
 scene_media_y=request.form.getlist('scene_media_y[]')
 scene_alignments=request.form.getlist('scene_alignment[]')
 scene_ctas=request.form.getlist('scene_cta[]')
 scene_files=request.files.getlist('scene_media[]')
 # Accept the earlier single-media form during a rolling deployment.
 legacy_upload=request.files.get('media') or request.files.get('image')
 if not scene_ids:
  scene_ids=['0']; scene_titles=[title]; scene_subtitles=[subtitle]; scene_targets=['']; scene_durations=['8']; scene_transitions=['fade']; scene_fonts=['modern']; scene_animations=['fade-up']; scene_layouts=['cinematic']; scene_positions=['left']; scene_colors=['#ffffff']; scene_title_sizes=['38']; scene_subtitle_sizes=['18']; scene_backgrounds=['#10283f']; scene_delays=['0']; scene_title_x=['8']; scene_title_y=['38']; scene_subtitle_x=['8']; scene_subtitle_y=['57']; scene_qr_urls=['']; scene_qr_x=['88']; scene_qr_y=['82']; scene_fits=['cover']; scene_media_x=['50']; scene_media_y=['50']; scene_alignments=['left']; scene_ctas=['Discover this school']; scene_files=[legacy_upload]
 if not (1 <= len(scene_ids) <= 20):
  return error_page('Campaign scene limit','A campaign must contain between 1 and 20 scenes.')
 scene_payload=[]
 saved_files=[]
 with conn() as c:
  old=c.execute('SELECT * FROM site_ads WHERE id=?',(ad_id,)).fetchone() if ad_id else None
  if ad_id and not old: abort(404)
  old_scenes={int(x['id']):dict(x) for x in c.execute('SELECT * FROM site_ad_scenes WHERE ad_id=?',(ad_id,)).fetchall()} if ad_id else {}
  before_snapshot=dict(old) if old else None
  if before_snapshot is not None: before_snapshot['_scene_snapshot']=[{k:v for k,v in item.items() if k not in ('ad_id','created_at','updated_at')} for item in old_scenes.values()]
  if len(scene_files)<len(scene_ids): scene_files += [None]*(len(scene_ids)-len(scene_files))
  for idx,raw_id in enumerate(scene_ids):
   try: scene_id=int(raw_id or 0)
   except (TypeError,ValueError): return error_page('Invalid scene','Refresh the Ad Studio and try again.')
   if scene_id and scene_id not in old_scenes:
    return error_page('Invalid scene','A scene could not be matched to this campaign. Refresh and try again.')
   previous=old_scenes.get(scene_id,{})
   # Legacy single-image/video adverts are wrapped as their first scene on first edit.
   fallback=old if old and scene_id==0 and idx==0 and not old_scenes else {}
   image_path=previous.get('image_path','') or fallback.get('image_path','')
   video_path=previous.get('video_path','') or fallback.get('video_path','')
   uploaded=scene_files[idx]
   if uploaded and uploaded.filename:
    ext=Path(secure_filename(uploaded.filename)).suffix.lower()
    mime=(uploaded.mimetype or '').lower()
    uploaded.seek(0,2); size=uploaded.tell(); uploaded.seek(0)
    image_types={'image/jpeg':{'.jpg','.jpeg'},'image/png':{'.png'},'image/webp':{'.webp'}}
    video_types={'video/mp4':{'.mp4'},'video/webm':{'.webm'}}
    if mime in image_types and ext in image_types[mime] and size<=8*1024*1024:
     filename=f'ad-scene-{secrets.token_hex(8)}{ext}'; uploaded.save(UPLOAD/filename); image_path='/uploads/'+filename; video_path=''; saved_files.append(filename)
    elif mime in video_types and ext in video_types[mime] and size<=30*1024*1024:
     filename=f'ad-scene-{secrets.token_hex(8)}{ext}'; uploaded.save(UPLOAD/filename); video_path='/uploads/'+filename; image_path=''; saved_files.append(filename)
    else:
     return error_page('Unsupported scene media','Each scene accepts JPG, PNG or WebP up to 8MB, or MP4 / WebM video up to 30MB. The total request limit is 120MB.')
   scene_title=safe(scene_titles[idx] if idx<len(scene_titles) else '',120) or title
   scene_subtitle=safe(scene_subtitles[idx] if idx<len(scene_subtitles) else '',180)
   raw_scene_target=safe(scene_targets[idx] if idx<len(scene_targets) else '',500)
   scene_target=safe_url(raw_scene_target) if raw_scene_target else ''
   if raw_scene_target and not scene_target:return error_page('Invalid scene destination','Use a complete https:// destination or leave it blank to use the campaign destination.')
   try: duration=max(3,min(60,int(scene_durations[idx] if idx<len(scene_durations) else 8)))
   except (TypeError,ValueError): return error_page('Invalid scene duration','Set each image scene to show for 3–60 seconds.')
   transition=(scene_transitions[idx] if idx<len(scene_transitions) else 'fade')
   if transition not in ('fade','cut','slide'): transition='fade'
   font_family=(scene_fonts[idx] if idx<len(scene_fonts) else 'modern')
   if font_family not in ('modern','editorial','rounded','condensed','classic'): font_family='modern'
   text_animation=(scene_animations[idx] if idx<len(scene_animations) else 'fade-up')
   if text_animation not in ('fade-up','fade','zoom','type','none'): text_animation='fade-up'
   layout_style=(scene_layouts[idx] if idx<len(scene_layouts) else 'cinematic')
   if layout_style not in ('overlay','cinematic','clean','poster','minimal'): layout_style='cinematic'
   text_position=(scene_positions[idx] if idx<len(scene_positions) else 'left')
   if text_position not in ('left','center','right'): text_position='left'
   text_color=(scene_colors[idx] if idx<len(scene_colors) else '#ffffff')
   if not re.fullmatch(r'#[0-9a-fA-F]{6}',text_color): text_color='#ffffff'
   background_color=(scene_backgrounds[idx] if idx<len(scene_backgrounds) else '#10283f')
   if not re.fullmatch(r'#[0-9a-fA-F]{6}',background_color): background_color='#10283f'
   def bounded_int(values, default, low, high):
    try:return max(low,min(high,int(values[idx] if idx<len(values) else default)))
    except (TypeError,ValueError):return default
   title_size=bounded_int(scene_title_sizes,38,18,100)
   subtitle_size=bounded_int(scene_subtitle_sizes,18,10,60)
   text_delay=bounded_int(scene_delays,0,0,30)
   title_x=bounded_int(scene_title_x,8,0,100); title_y=bounded_int(scene_title_y,38,0,100)
   subtitle_x=bounded_int(scene_subtitle_x,8,0,100); subtitle_y=bounded_int(scene_subtitle_y,57,0,100)
   qr_x=bounded_int(scene_qr_x,88,0,100); qr_y=bounded_int(scene_qr_y,82,0,100)
   media_x=bounded_int(scene_media_x,50,0,100); media_y=bounded_int(scene_media_y,50,0,100)
   text_alignment=(scene_alignments[idx] if idx<len(scene_alignments) else 'left')
   if text_alignment not in ('left','center','right'):text_alignment='left'
   raw_qr=safe(scene_qr_urls[idx] if idx<len(scene_qr_urls) else '',500)
   qr_url=safe_url(raw_qr) if raw_qr else ''
   if raw_qr and not qr_url:return error_page('Invalid QR destination','Use a complete https:// URL for the QR code, or leave it blank.')
   media_fit=(scene_fits[idx] if idx<len(scene_fits) else 'cover')
   if media_fit not in ('cover','contain'):media_fit='cover'
   cta_text=safe(scene_ctas[idx] if idx<len(scene_ctas) else 'Discover this school',60) or 'Discover this school'
   if not image_path and not video_path:
    return error_page('Scene artwork required',f'Add an image or video to scene {idx+1}. Each scene needs its own visual.')
   scene_payload.append({'id':scene_id,'title':scene_title,'subtitle':scene_subtitle,'image_path':image_path,'video_path':video_path,'target_url':scene_target,'duration_seconds':duration,'sort_order':idx,'transition':transition,'font_family':font_family,'text_animation':text_animation,'layout_style':layout_style,'text_position':text_position,'text_color':text_color,'title_size':title_size,'subtitle_size':subtitle_size,'background_color':background_color,'text_delay':text_delay,'title_x':title_x,'title_y':title_y,'subtitle_x':subtitle_x,'subtitle_y':subtitle_y,'qr_url':qr_url,'qr_x':qr_x,'qr_y':qr_y,'media_fit':media_fit,'media_x':media_x,'media_y':media_y,'text_alignment':text_alignment,'cta_text':cta_text})
  if ad_id:
   before=dict(old)
   before['scenes']=[dict(x) for x in old_scenes.values()]
   c.execute('UPDATE site_ads SET title=?,subtitle=?,target_url=?,slot=?,placement=?,sort_order=?,active=?,starts_at=?,ends_at=?,updated_at=? WHERE id=?',
    (title,subtitle,target,slot,placement,sort_order,active,starts_at,ends_at,now(),ad_id))
  else:
   cur=c.execute('INSERT INTO site_ads(title,subtitle,image_path,video_path,target_url,slot,placement,sort_order,active,starts_at,ends_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
    (title,subtitle,'','',target,slot,placement,sort_order,active,starts_at,ends_at,now(),now()))
   ad_id=cur.lastrowid
  retained=[]
  for scene in scene_payload:
   values=(ad_id,scene['title'],scene['subtitle'],scene['image_path'],scene['video_path'],scene['target_url'],scene['duration_seconds'],scene['sort_order'],scene['transition'],now())
   if scene['id']:
    c.execute('UPDATE site_ad_scenes SET title=?,subtitle=?,image_path=?,video_path=?,target_url=?,duration_seconds=?,sort_order=?,transition=?,font_family=?,text_animation=?,layout_style=?,text_position=?,text_color=?,title_size=?,subtitle_size=?,background_color=?,text_delay=?,title_x=?,title_y=?,subtitle_x=?,subtitle_y=?,qr_url=?,qr_x=?,qr_y=?,media_fit=?,media_x=?,media_y=?,text_alignment=?,cta_text=?,updated_at=? WHERE id=? AND ad_id=?',
      (scene['title'],scene['subtitle'],scene['image_path'],scene['video_path'],scene['target_url'],scene['duration_seconds'],scene['sort_order'],scene['transition'],scene['font_family'],scene['text_animation'],scene['layout_style'],scene['text_position'],scene['text_color'],scene['title_size'],scene['subtitle_size'],scene['background_color'],scene['text_delay'],scene['title_x'],scene['title_y'],scene['subtitle_x'],scene['subtitle_y'],scene['qr_url'],scene['qr_x'],scene['qr_y'],scene['media_fit'],scene['media_x'],scene['media_y'],scene['text_alignment'],scene['cta_text'],now(),scene['id'],ad_id))
    retained.append(scene['id'])
   else:
    cur=c.execute('INSERT INTO site_ad_scenes(ad_id,title,subtitle,image_path,video_path,target_url,duration_seconds,sort_order,transition,font_family,text_animation,layout_style,text_position,text_color,title_size,subtitle_size,background_color,text_delay,title_x,title_y,subtitle_x,subtitle_y,qr_url,qr_x,qr_y,media_fit,media_x,media_y,text_alignment,cta_text,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(ad_id,scene['title'],scene['subtitle'],scene['image_path'],scene['video_path'],scene['target_url'],scene['duration_seconds'],scene['sort_order'],scene['transition'],scene['font_family'],scene['text_animation'],scene['layout_style'],scene['text_position'],scene['text_color'],scene['title_size'],scene['subtitle_size'],scene['background_color'],scene['text_delay'],scene['title_x'],scene['title_y'],scene['subtitle_x'],scene['subtitle_y'],scene['qr_url'],scene['qr_x'],scene['qr_y'],scene['media_fit'],scene['media_x'],scene['media_y'],scene['text_alignment'],scene['cta_text'],now(),now()))
    retained.append(cur.lastrowid)
  placeholders=','.join('?' for _ in retained)
  c.execute(f'DELETE FROM site_ad_scenes WHERE ad_id=? AND id NOT IN ({placeholders})',[ad_id,*retained])
  first=scene_payload[0]
  c.execute('UPDATE site_ads SET image_path=?,video_path=?,updated_at=? WHERE id=?',(first['image_path'],first['video_path'],now(),ad_id))
  after=c.execute('SELECT * FROM site_ads WHERE id=?',(ad_id,)).fetchone()
  store_ad_version(c,ad_id,'updated' if old else 'created',before if old else None,after)
 audit('tv_ad_campaign_saved','advert',ad_id,title+' · '+placement+' · '+str(len(scene_payload))+' scenes')
 return redirect(f'/admin/ad-studio?tier={placement}&ad_id={ad_id}&saved=1')

@app.post('/admin/ads/<int:ad_id>/delete')
def admin_ad_delete(ad_id):
 r=admin_guard()
 if r:return r
 with conn() as c:
  old=c.execute('SELECT * FROM site_ads WHERE id=?',(ad_id,)).fetchone()
  if not old:abort(404)
  store_ad_version(c,ad_id,'deleted',old,None)
  c.execute('DELETE FROM site_ads WHERE id=?',(ad_id,))
 audit('side_ad_deleted','advert',ad_id,'Advert removed from rotation; the edit history is retained')
 return redirect('/admin/ad-studio')

@app.post('/admin/portal-pricing')
def admin_portal_pricing_save():
 r=admin_guard()
 if r:return r
 # Validate every field before writing any of them, so one bad value cannot
 # leave the pricing table partially updated.
 parsed={}
 for key in PORTAL_PRICE_KEYS.values():
  raw=safe(request.form.get(key),40)
  if raw=='':
   parsed[key]=None
   continue
  try:
   numeric=float(raw)
   if not numeric.is_integer(): raise ValueError
   parsed[key]=max(0,min(100000000,int(numeric)))
  except (TypeError,ValueError):
   return error_page('Invalid portal price','Enter a whole-number KES amount, use 0 for a free item, or leave the field blank to mark it not configured.')
 try:
  deposit_percent=int(request.form.get('deposit_percent','50'))
  if not 10<=deposit_percent<=100: raise ValueError
 except (TypeError,ValueError):
  return error_page('Invalid deposit percentage','Set the initial deposit between 10% and 100%.')
 with conn() as c:
  for key,value in parsed.items():
   if value is None:
    c.execute('DELETE FROM site_settings WHERE key=?',(key,))
   else:
    c.execute('INSERT INTO site_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,str(value)))
  c.execute("INSERT INTO site_settings(key,value) VALUES('portal_deposit_percent',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(deposit_percent),))
 audit('portal_pricing_updated','settings',None,'Portal package pricing and '+str(deposit_percent)+'% initial deposit updated')
 return redirect('/admin/portal-pricing')
@app.post('/sponsored/<int:ad_id>/impression')
@limiter.limit('180 per minute')
def sponsored_ad_impression(ad_id):
 t=now()
 with conn() as c:
  ad=c.execute("SELECT id,COALESCE(NULLIF(placement,''),slot) AS placement FROM site_ads WHERE id=? AND COALESCE(active,1)=1 AND (COALESCE(starts_at,'')='' OR starts_at<=?) AND (COALESCE(ends_at,'')='' OR ends_at>=?)",(ad_id,t,t)).fetchone()
  if not ad:return {'ok':False},404
  c.execute('INSERT INTO site_ad_impressions(ad_id,slot,created_at) VALUES(?,?,?)',(ad_id,ad['placement'],t))
 return {'ok':True}

@app.get('/sponsored/<int:ad_id>/scene/<int:scene_id>')
def sponsored_ad_scene_click(ad_id, scene_id):
 t=now()
 with conn() as c:
  ad=c.execute("SELECT id,target_url FROM site_ads WHERE id=? AND COALESCE(active,1)=1 AND (COALESCE(starts_at,'')='' OR starts_at<=?) AND (COALESCE(ends_at,'')='' OR ends_at>=?)",(ad_id,t,t)).fetchone()
  if not ad: abort(404)
  scene=c.execute('SELECT target_url FROM site_ad_scenes WHERE id=? AND ad_id=?',(scene_id,ad_id)).fetchone() if scene_id else None
  c.execute('INSERT INTO site_ad_clicks(ad_id,created_at) VALUES(?,?)',(ad_id,t))
 destination=safe_url((scene['target_url'] if scene and scene['target_url'] else ad['target_url']))
 return redirect(destination or '/',code=302)

@app.get('/sponsored/<int:ad_id>')
def sponsored_ad_click(ad_id):
 t=now()
 with conn() as c:
  ad=c.execute("SELECT id,target_url FROM site_ads WHERE id=? AND COALESCE(active,1)=1 AND (COALESCE(starts_at,'')='' OR starts_at<=?) AND (COALESCE(ends_at,'')='' OR ends_at>=?)",(ad_id,t,t)).fetchone()
  if not ad:abort(404)
  c.execute('INSERT INTO site_ad_clicks(ad_id,created_at) VALUES(?,?)',(ad_id,t))
 destination=safe_url(ad['target_url'])
 return redirect(destination or '/',code=302)

@app.get('/privacy')
def privacy():return page('privacy')
@app.get('/admin/login')
def admin_login():
 if session.get('admin'):return redirect('/admin')
 session['csrfToken']=secrets.token_hex(32); response=page('admin-login',error=''); return response
@app.post('/admin/login')
@limiter.limit('8 per 15 minutes')
def admin_login_post():
 username=safe(request.form.get('username'),120); password=request.form.get('password','')
 valid_user=hmac.compare_digest(username.encode(),ADMIN_USERNAME.encode())
 valid_pw=bcrypt.checkpw(password.encode(),ADMIN_PASSWORD_HASH) if ADMIN_PASSWORD_HASH and password else (not PROD and password=='admin12345')
 if not(valid_user and valid_pw):audit('admin_login_failed','admin',None,username); return page('admin-login',error='Those login details did not match.'),401
 session.clear()
 try: app.session_interface.regenerate(session)
 except Exception: pass
 session['admin']=True; session['adminUsername']=username; session['csrfToken']=secrets.token_hex(32); session.permanent=True; audit('admin_login','admin',None,username); return redirect('/admin/institutions')
@app.post('/admin/logout')
def admin_logout():
 r=admin_guard()
 if r:return r
 session.clear(); return redirect('/admin/login')
@app.post('/admin/claims/<int:claim_id>/review')
def admin_claim_review(claim_id):
 r=admin_guard()
 if r:return r
 decision=safe(request.form.get('decision'),20)
 if decision not in ('approved','rejected'):return error_page('Choose a decision','Select approve or reject for this school profile claim.')
 with conn() as c: claim=c.execute('SELECT * FROM school_claim_requests WHERE id=?',(claim_id,)).fetchone()
 if not claim:abort(404)
 trust=safe(request.form.get('trust_status'),20)
 if trust not in ('recognised','official'):trust='recognised'
 account_id=None
 if decision=='approved':
  account_id=get_or_create_customer(claim['contact_name'],claim['phone'],claim['email'])
  with conn() as c:
   c.execute("UPDATE schools SET owner_account_id=?,trust_status=?,updated_at=? WHERE id=?",(account_id,trust,now(),claim['school_id']))
   c.execute("UPDATE school_claim_requests SET status='approved',reviewed_at=? WHERE id=?",(now(),claim_id))
   credentials=c.execute('SELECT password_hash FROM school_claim_passwords WHERE claim_id=?',(claim_id,)).fetchone()
   if credentials:
    c.execute("INSERT INTO school_owner_accounts(school_id,phone,email,password_hash,active,created_at) VALUES(?,?,?,?,1,?) ON CONFLICT(school_id) DO UPDATE SET phone=excluded.phone,email=excluded.email,password_hash=excluded.password_hash,active=1",(claim['school_id'],claim['phone'],claim['email'],credentials['password_hash'],now()))
   c.execute('DELETE FROM school_claim_passwords WHERE claim_id=?',(claim_id,))
 else:
  with conn() as c:
   c.execute("UPDATE school_claim_requests SET status='rejected',reviewed_at=? WHERE id=?",(now(),claim_id))
   c.execute('DELETE FROM school_claim_passwords WHERE claim_id=?',(claim_id,))
 audit('school_profile_claim_'+decision,'school_claim',claim_id,('Linked customer record and marked '+trust) if decision=='approved' else 'Claim request rejected')
 return redirect('/admin/claims')

@app.get('/admin/recording-studio')
def admin_recording_studio():
 r=admin_required()
 if r:return r
 ctx=base_context()
 if not ctx.get('screenRecorderEnabled'):
  return redirect('/admin/settings#screen-recorder')
 ctx.update(robots='noindex,nofollow',metaTitle='Screen Recording Studio | Kenya Schools',metaDescription='Record the public Kenya Schools website locally on your computer.',canonical=current_site()+'/admin/recording-studio',isScreenRecorder=True)
 response=make_response(render_template('screen-recorder.html',**ctx))
 response.headers['Cache-Control']='no-store, no-cache, must-revalidate, max-age=0'
 response.headers['Pragma']='no-cache'
 return response

@app.get('/admin/screen-recorder/status')
def admin_screen_recorder_status():
 if not session.get('admin'):
  return jsonify({'enabled':False}),403
 with conn() as c:
  row=c.execute("SELECT value FROM site_settings WHERE key='screen_recorder_enabled'").fetchone()
 value=str(row['value'] if row else '0').strip().lower()
 response=make_response(jsonify({'enabled':value in ('1','true','yes','on','enabled')}))
 response.headers['Cache-Control']='no-store, no-cache, must-revalidate, max-age=0'
 return response

@app.get('/admin')
@app.get('/admin/<section>')
def admin_dashboard(section='overview'):
 allowed_sections={'overview','institutions','claims','reviews','marketplace','inbox','archive','portal-pricing','featured','referrals','visitors','payments','settings','system'}
 if section not in allowed_sections: abort(404)
 r=admin_required()
 if r:return r
 with conn() as c:
  schools=[dict(x) for x in c.execute("SELECT * FROM schools ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,created_at DESC LIMIT 100").fetchall()]
  institution_suggestions=[dict(x) for x in c.execute("SELECT * FROM institution_suggestions ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'needs_info' THEN 1 ELSE 2 END,id DESC LIMIT 150").fetchall()]
  props=[dict(x) for x in c.execute("SELECT * FROM properties ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC LIMIT 30").fetchall()]
  errors=[dict(x) for x in c.execute('SELECT * FROM admin_errors ORDER BY id DESC LIMIT 12').fetchall()]
  enquiries=[dict(x) for x in c.execute("SELECT e.*,s.name AS school_name FROM enquiries e LEFT JOIN schools s ON s.id=e.school_id WHERE COALESCE(e.deleted_at,'')='' ORDER BY e.id DESC").fetchall()]
  portals=[dict(x) for x in c.execute("SELECT * FROM portal_enquiries WHERE COALESCE(deleted_at,'')='' ORDER BY id DESC").fetchall()]
  messages=[dict(x) for x in c.execute("SELECT * FROM contact_messages WHERE COALESCE(deleted_at,'')='' ORDER BY id DESC").fetchall()]
  archived_enquiries=[dict(x) for x in c.execute("SELECT e.*,s.name AS school_name FROM enquiries e LEFT JOIN schools s ON s.id=e.school_id WHERE COALESCE(e.deleted_at,'')<>'' ORDER BY e.id DESC LIMIT 100").fetchall()]
  archived_portals=[dict(x) for x in c.execute("SELECT * FROM portal_enquiries WHERE COALESCE(deleted_at,'')<>'' ORDER BY id DESC LIMIT 100").fetchall()]
  archived_messages=[dict(x) for x in c.execute("SELECT * FROM contact_messages WHERE COALESCE(deleted_at,'')<>'' ORDER BY id DESC LIMIT 100").fetchall()]
  message_replies={}
  for reply in c.execute('SELECT * FROM message_replies ORDER BY id DESC LIMIT 500').fetchall():
   key=f"{reply['message_type']}:{reply['message_id']}"
   message_replies.setdefault(key,[]).append(dict(reply))
  message_thread_replies={}
  for reply in c.execute('SELECT * FROM message_thread_replies ORDER BY id DESC LIMIT 1000').fetchall():
   key=f"{reply['message_type']}:{reply['message_id']}"
   message_thread_replies.setdefault(key,[]).append(dict(reply))
  site_ads=[dict(x) for x in c.execute("SELECT a.*, (SELECT COUNT(*) FROM site_ad_clicks sc WHERE sc.ad_id=a.id) AS clicks, (SELECT COUNT(*) FROM site_ad_impressions si WHERE si.ad_id=a.id) AS impressions, (SELECT COUNT(*) FROM site_ad_versions sv WHERE sv.ad_id=a.id) AS edit_count FROM site_ads a ORDER BY CASE COALESCE(NULLIF(placement,''),slot) WHEN 'screen1' THEN 1 WHEN 'left' THEN 1 WHEN 'screen2' THEN 2 WHEN 'right' THEN 2 WHEN 'screen3' THEN 3 WHEN 'screen4' THEN 4 ELSE 5 END,sort_order,id DESC").fetchall()]
  for ad in site_ads:
   ad['scenes']=[dict(x) for x in c.execute('SELECT * FROM site_ad_scenes WHERE ad_id=? ORDER BY sort_order,id',(ad['id'],)).fetchall()]
   if not ad['scenes']:
    ad['scenes']=[{'id':0,'title':ad.get('title',''),'subtitle':ad.get('subtitle',''),'image_path':ad.get('image_path',''),'video_path':ad.get('video_path',''),'target_url':'','duration_seconds':8,'sort_order':0,'transition':'fade'}]
   ad['versions']=[dict(v) for v in c.execute('SELECT action,created_at,changed_by,before_json,after_json FROM site_ad_versions WHERE ad_id=? ORDER BY id DESC LIMIT 8',(ad['id'],)).fetchall()]
   for version in ad['versions']:
    try: version['before_data']=json.loads(version.get('before_json') or '{}')
    except Exception: version['before_data']={}
    try: version['after_data']=json.loads(version.get('after_json') or '{}')
    except Exception: version['after_data']={}
  featured_schools=[dict(x) for x in c.execute("SELECT id,name,county,slug,manual_featured_rank FROM schools WHERE status='published' ORDER BY CASE WHEN manual_featured_rank>0 THEN 0 ELSE 1 END,manual_featured_rank,name COLLATE NOCASE LIMIT 80").fetchall()]
  school_claims=[dict(x) for x in c.execute("SELECT r.*,s.name AS school_name,s.slug AS school_slug,s.county,s.town,CASE WHEN cp.claim_id IS NULL THEN 0 ELSE 1 END AS owner_access_ready FROM school_claim_requests r JOIN schools s ON s.id=r.school_id LEFT JOIN school_claim_passwords cp ON cp.claim_id=r.id ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END,r.id DESC LIMIT 150").fetchall()]
  school_owner_updates=[dict(x) for x in c.execute("SELECT u.*,s.name AS school_name,o.phone,o.email FROM school_owner_update_requests u JOIN schools s ON s.id=u.school_id JOIN school_owner_accounts o ON o.id=u.owner_id ORDER BY CASE u.status WHEN 'pending' THEN 0 ELSE 1 END,u.id DESC LIMIT 100").fetchall()]
  for item in school_owner_updates:
   try:item['changes']=json.loads(item.get('changes_json') or '{}')
   except Exception:item['changes']={}
  school_intakes=[dict(x) for x in c.execute("SELECT i.*,s.name AS school_name,o.phone,o.email FROM school_intake_notices i JOIN schools s ON s.id=i.school_id JOIN school_owner_accounts o ON o.id=i.owner_id ORDER BY CASE i.status WHEN 'pending' THEN 0 ELSE 1 END,i.id DESC LIMIT 100").fetchall()]
  school_owners=[dict(x) for x in c.execute("SELECT o.*,s.name AS school_name FROM school_owner_accounts o JOIN schools s ON s.id=o.school_id ORDER BY o.id DESC LIMIT 100").fetchall()]
  reviews=[dict(x) for x in c.execute("SELECT r.*,s.name AS school_name,s.slug AS school_slug FROM institution_reviews r JOIN schools s ON s.id=r.school_id ORDER BY CASE r.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,r.created_at DESC LIMIT 80").fetchall()]
  stats={k:c.execute(sql).fetchone()[0] for k,sql in [('schools',"SELECT COUNT(*) FROM schools WHERE status='published'"),('pending',"SELECT COUNT(*) FROM schools WHERE status='pending'"),('expired',"SELECT COUNT(*) FROM schools WHERE status='expired'"),('properties',"SELECT COUNT(*) FROM properties WHERE status='pending'"),('enquiries','SELECT COUNT(*) FROM enquiries'),('reviews_pending',"SELECT COUNT(*) FROM institution_reviews WHERE status='pending'"),('reviews_approved',"SELECT COUNT(*) FROM institution_reviews WHERE status='approved'"),('reviews_total',"SELECT COUNT(*) FROM institution_reviews"),('institution_suggestions_pending',"SELECT COUNT(*) FROM institution_suggestions WHERE status='pending'"),('visitors_today',"SELECT COUNT(DISTINCT visitor_key) FROM visitor_events WHERE date(created_at)=date('now')"),('visits_today',"SELECT COUNT(*) FROM visitor_events WHERE date(created_at)=date('now')"),('visitors_total',"SELECT COUNT(DISTINCT visitor_key) FROM visitor_events"),('accounts','SELECT COUNT(*) FROM customer_accounts')]}
  settings={r['key']:r['value'] for r in c.execute('SELECT key,value FROM site_settings')}
  if not settings.get('contact_email'):settings['contact_email']='tororinnovations@gmail.com'
  visitor_paths=[dict(x) for x in c.execute("SELECT path,COUNT(*) AS hits,COUNT(DISTINCT visitor_key) AS visitors FROM visitor_events WHERE created_at>=? GROUP BY path ORDER BY hits DESC LIMIT 12",((datetime.now(timezone.utc)-timedelta(days=7)).isoformat(),)).fetchall()]
  visitor_days=[dict(x) for x in c.execute("SELECT date(created_at) AS day,COUNT(DISTINCT visitor_key) AS visitors,COUNT(*) AS views FROM visitor_events WHERE created_at>=? GROUP BY date(created_at) ORDER BY day DESC LIMIT 14",((datetime.now(timezone.utc)-timedelta(days=14)).isoformat(),)).fetchall()]
  accounts=[dict(x) for x in c.execute('SELECT * FROM customer_accounts ORDER BY id DESC LIMIT 30').fetchall()]
  payments=[dict(x) for x in c.execute("SELECT p.*,a.full_name,a.phone,a.email,s.name AS school_name FROM payment_records p LEFT JOIN customer_accounts a ON a.id=p.account_id LEFT JOIN schools s ON s.id=p.school_id ORDER BY p.id DESC LIMIT 40").fetchall()]
  c.execute("UPDATE referral_rewards SET status='payable' WHERE status='pending_clearance' AND available_at<=?",(now(),))
  referrers=[dict(x) for x in c.execute("SELECT rp.*,COUNT(DISTINCT sr.id) AS referral_count,COUNT(DISTINCT CASE WHEN sr.status='converted' THEN sr.id END) AS converted_count,COALESCE(SUM(CASE WHEN rr.status IN ('pending_clearance','payable') THEN rr.amount_kes ELSE 0 END),0) AS unpaid_kes,COALESCE(SUM(CASE WHEN rr.status='paid' THEN rr.amount_kes ELSE 0 END),0) AS paid_kes FROM referral_partners rp LEFT JOIN school_referrals sr ON sr.referrer_id=rp.id LEFT JOIN referral_rewards rr ON rr.referral_id=sr.id GROUP BY rp.id ORDER BY rp.id DESC LIMIT 100").fetchall()]
  referral_items=[dict(x) for x in c.execute("SELECT rr.*,rp.full_name AS referrer_name,rp.phone AS referrer_phone,s.name AS school_name,p.amount AS advert_amount,p.reference AS advert_reference FROM referral_rewards rr JOIN school_referrals sr ON sr.id=rr.referral_id JOIN referral_partners rp ON rp.id=sr.referrer_id JOIN schools s ON s.id=sr.school_id JOIN payment_records p ON p.id=rr.payment_record_id ORDER BY rr.id DESC LIMIT 100").fetchall()]
  unconverted_referrals=[dict(x) for x in c.execute("SELECT sr.id,sr.created_at,rp.full_name AS referrer_name,rp.phone AS referrer_phone,s.name AS school_name,s.county FROM school_referrals sr JOIN referral_partners rp ON rp.id=sr.referrer_id JOIN schools s ON s.id=sr.school_id WHERE sr.status='registered' AND NOT EXISTS (SELECT 1 FROM payment_records p WHERE p.referral_id=sr.id AND p.purpose='Institution promotion' AND p.status NOT IN ('rejected','refunded')) ORDER BY sr.id DESC LIMIT 100").fetchall()]
  referral_stats={'partners':c.execute('SELECT COUNT(*) FROM referral_partners').fetchone()[0],'referrals':c.execute('SELECT COUNT(*) FROM school_referrals').fetchone()[0],'converted':c.execute("SELECT COUNT(*) FROM school_referrals WHERE status='converted'").fetchone()[0],'pending_kes':c.execute("SELECT COALESCE(SUM(amount_kes),0) FROM referral_rewards WHERE status IN ('pending_clearance','payable')").fetchone()[0],'paid_kes':c.execute("SELECT COALESCE(SUM(amount_kes),0) FROM referral_rewards WHERE status='paid'").fetchone()[0]}
  latest_restore=c.execute("SELECT detail FROM audit_events WHERE action='database_restored' ORDER BY id DESC LIMIT 1").fetchone()
 database_backups=[]
 restore_safety_backup=None
 if latest_restore:
  match=re.search(r'pre-restore copy (schools-\d{8}T\d{6}Z\.sqlite)',latest_restore['detail'] or '')
  if match:
   candidate=BACKUP/match.group(1)
   if candidate.is_file():restore_safety_backup={'name':candidate.name,'size_kb':round(candidate.stat().st_size/1024)}
 for backup_file in sorted(BACKUP.glob('schools-*.sqlite'),key=lambda f:f.stat().st_mtime,reverse=True)[:15]:
  try:
   database_backups.append({'name':backup_file.name,'size_kb':round(backup_file.stat().st_size/1024),'modified':datetime.fromtimestamp(backup_file.stat().st_mtime,timezone.utc).strftime('%d %b %Y · %H:%M UTC')})
  except OSError:pass

 ctx=base_context(); ctx.update(robots='noindex,nofollow',metaTitle='Admin Dashboard | Kenya Schools',activeAdminPage=section,schools=schools,institutionSuggestions=institution_suggestions,properties=props,errors=errors,enquiries=enquiries,portalEnquiries=portals,contactMessages=messages,archivedEnquiries=archived_enquiries,archivedPortalEnquiries=archived_portals,archivedContactMessages=archived_messages,messageReplies=message_replies,messageThreadReplies=message_thread_replies,siteAds=site_ads,adDatetime=ad_datetime_input,featuredSchools=featured_schools,schoolClaims=school_claims,schoolOwnerUpdates=school_owner_updates,schoolIntakes=school_intakes,schoolOwners=school_owners,portalPricing=portal_pricing(),portalStatuses=PORTAL_STATUS,reviews=reviews,stats=stats,settings=settings,visitorPaths=visitor_paths,visitorDays=visitor_days,payments=payments,accounts=accounts,referrers=referrers,referralItems=referral_items,unconvertedReferrals=unconverted_referrals,referralStats=referral_stats,databaseBackups=database_backups,restoreSafetyBackup=restore_safety_backup)
 if section=='inbox':
  try: selected_id=int(request.args.get('id','0') or 0)
  except (TypeError,ValueError): selected_id=0
  selected_type=safe(request.args.get('type'),20)
  with conn() as inbox_conn:
   inbox_threads,selected_thread=build_admin_inbox_threads(inbox_conn,selected_type,selected_id,mark_selected=True)
  ctx.update(inboxThreads=inbox_threads,selectedThread=selected_thread,inboxUnreadCount=sum(1 for item in inbox_threads if item['unread']))
  return render_template('admin-inbox.html',**ctx)
 return render_template('admin-dashboard.html',**ctx)
@app.get('/admin/directory')
def admin_directory_manager():
 r=admin_required()
 if r:return r
 query=safe(request.args.get('q'),120)
 category=safe(request.args.get('category'),30)
 status=safe(request.args.get('status'),30)
 if category not in ('','school','college','university'):category=''
 if status not in ('','published','pending','expired','rejected'):status=''
 try:page_number=max(1,int(request.args.get('page','1')))
 except (TypeError,ValueError):page_number=1
 page_size=30; conditions=[]; params=[]
 if query:
  conditions.append('(name LIKE ? OR slug LIKE ? OR campus_name LIKE ? OR town LIKE ? OR county LIKE ?)')
  params.extend([f'%{query}%']*5)
 if category:conditions.append('category=?');params.append(category)
 if status:conditions.append('status=?');params.append(status)
 where=(' WHERE '+' AND '.join(conditions)) if conditions else ''
 with conn() as c:
  total=c.execute('SELECT COUNT(*) FROM schools'+where,params).fetchone()[0]
  pages=max(1,(total+page_size-1)//page_size)
  page_number=min(page_number,pages)
  rows=[dict(x) for x in c.execute("SELECT * FROM schools"+where+" ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END, name COLLATE NOCASE LIMIT ? OFFSET ?",(*params,page_size,(page_number-1)*page_size)).fetchall()]
  for item in rows:
   try:item['gallery']=json.loads(item.get('photos_json') or '[]')
   except Exception:item['gallery']=[]
  parent_institutions=[dict(x) for x in c.execute("SELECT id,name,category,campus_name,county,town FROM schools WHERE category IN ('school','university','college') AND status='published' ORDER BY name COLLATE NOCASE LIMIT 1200").fetchall()]
 ctx=base_context()
 ctx.update(robots='noindex,nofollow',metaTitle='Directory Editor | Kenya Schools',activeAdminPage='directory-manager',directoryRecords=rows,directoryTotal=total,directoryQuery=query,directoryCategory=category,directoryStatus=status,directoryPage=page_number,directoryPages=pages,parentInstitutions=parent_institutions,counties=COUNTIES)
 return render_template('admin-directory-manager.html',**ctx)

@app.post('/admin/schools/create')
def admin_school_create():
 r=admin_guard()
 if r:return r
 name=safe(request.form.get('name'),180)
 if not name:return error_page('Institution name required','Enter the institution name before saving.')
 category=safe(request.form.get('category'),30) or 'school'
 if category not in ('school','college','university'):return error_page('Invalid institution type','Choose school, college / TVET or university.')
 parent_raw=safe(request.form.get('parent_institution_id'),20)
 try:parent_id=int(parent_raw) if parent_raw else None
 except ValueError:return error_page('Invalid parent institution','Choose an existing parent institution or leave it blank.')
 if parent_id:
  with conn() as c:
   if not c.execute('SELECT 1 FROM schools WHERE id=?',(parent_id,)).fetchone():return error_page('Parent institution not found','Choose an existing parent institution.')
 levels=safe(request.form.get('levels'),500)
 campus_name=safe(request.form.get('campus_name'),160)
 fields={
  'ownership':safe(request.form.get('ownership'),40),'county':safe(request.form.get('county'),80),'town':safe(request.form.get('town'),100),
  'accommodation':safe(request.form.get('accommodation'),60),'gender':safe(request.form.get('gender'),40),'curriculum':safe(request.form.get('curriculum'),150),
  'address':safe(request.form.get('address'),300),'phone':safe(request.form.get('phone'),60),'whatsapp':safe(request.form.get('whatsapp'),60),
  'email':safe(request.form.get('email'),160),'website':safe_url(request.form.get('website')),'description':safe(request.form.get('description'),3000),
  'video_url':safe_url(request.form.get('video_url'))
 }
 allowed_images={'image/jpeg':('.jpg','.jpeg'),'image/png':('.png',),'image/webp':('.webp',)}
 incoming=[]
 for key in ('cover_photo','logo_photo'):
  item=request.files.get(key)
  if item and item.filename:incoming.append((key,item))
 for item in request.files.getlist('gallery_photos'):
  if item and item.filename:incoming.append(('gallery',item))
 for key,item in incoming:
  ext=Path(secure_filename(item.filename)).suffix.lower()
  if item.mimetype not in allowed_images or ext not in allowed_images[item.mimetype]:return error_page('Unsupported image','Upload JPG, PNG or WebP images only.')
  item.seek(0,2); size=item.tell(); item.seek(0)
  if size>8*1024*1024:return error_page('Image too large','Each image must be 8MB or smaller.')
 media={'cover_path':'','logo_path':''}; gallery=[]
 for key,item in incoming:
  ext=Path(secure_filename(item.filename)).suffix.lower(); filename=f"{int(time.time()*1000)}-{secrets.token_hex(5)}{ext}"; item.save(UPLOAD/filename); path='/uploads/'+filename
  if key=='cover_photo':media['cover_path']=path
  elif key=='logo_photo':media['logo_path']=path
  else:gallery.append(path)
 if media['cover_path'] and media['cover_path'] not in gallery:gallery.insert(0,media['cover_path'])
 stamp=now(); slug=slugify(name) or 'institution'
 with conn() as c:
  candidate=slug; suffix=2
  while c.execute('SELECT 1 FROM schools WHERE slug=?',(candidate,)).fetchone():
   candidate=f'{slug[:68]}-{suffix}';suffix+=1
  slug=candidate
  c.execute("""INSERT INTO schools(name,slug,category,ownership,levels,county,town,accommodation,gender,curriculum,address,phone,whatsapp,email,website,description,video_url,campus_name,parent_institution_id,logo_path,cover_path,photos_json,trust_status,promotion_tier,status,source_note,is_seeded,posted_at,expires_at,last_renewed_at,created_at,updated_at)
   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'unverified','none','published','Administrator-created directory record. Verify the institution and campus details before marking it recognised or confirmed.',0,?,'','',?,?)""",(name,slug,category,fields['ownership'],levels,fields['county'],fields['town'],fields['accommodation'],fields['gender'],fields['curriculum'],fields['address'],fields['phone'],fields['whatsapp'],fields['email'],fields['website'],fields['description'],fields['video_url'],campus_name,parent_id,media['logo_path'],media['cover_path'],json.dumps(gallery),stamp,stamp,stamp))
  rid=c.execute('SELECT id FROM schools WHERE slug=?',(slug,)).fetchone()['id']
 # New profile media is optional; images can also be uploaded later from its Edit record form.
 audit('institution_created','school',rid,f'{name} · {category} · {campus_name}')
 return redirect('/admin/directory?q='+quote_plus(name)+'&saved=1')

@app.get('/admin/ad-studio')
def admin_ad_studio():
 r=admin_required()
 if r:return r
 with conn() as c:
  site_ads=[dict(x) for x in c.execute("SELECT a.*, (SELECT COUNT(*) FROM site_ad_clicks sc WHERE sc.ad_id=a.id) AS clicks, (SELECT COUNT(*) FROM site_ad_impressions si WHERE si.ad_id=a.id) AS impressions, (SELECT COUNT(*) FROM site_ad_versions sv WHERE sv.ad_id=a.id) AS edit_count FROM site_ads a ORDER BY CASE COALESCE(NULLIF(placement,''),slot) WHEN 'screen1' THEN 1 WHEN 'left' THEN 1 WHEN 'screen2' THEN 2 WHEN 'right' THEN 2 WHEN 'screen3' THEN 3 WHEN 'screen4' THEN 4 ELSE 5 END,sort_order,id DESC").fetchall()]
  for ad in site_ads:
   ad['scenes']=[dict(x) for x in c.execute('SELECT * FROM site_ad_scenes WHERE ad_id=? ORDER BY sort_order,id',(ad['id'],)).fetchall()]
   if not ad['scenes']:
    ad['scenes']=[{'id':0,'title':ad.get('title',''),'subtitle':ad.get('subtitle',''),'image_path':ad.get('image_path',''),'video_path':ad.get('video_path',''),'target_url':'','duration_seconds':8,'sort_order':0,'transition':'fade','font_family':'modern','text_animation':'fade-up','layout_style':'cinematic','text_position':'left','text_color':'#ffffff','title_size':38,'subtitle_size':18,'background_color':'#10283f','text_delay':0,'title_x':8,'title_y':38,'subtitle_x':8,'subtitle_y':57,'qr_url':'','qr_x':88,'qr_y':82,'media_fit':'cover','media_x':50,'media_y':50,'text_alignment':'left','cta_text':'Discover this school'}]
 ctx=base_context(); ctx.update(robots='noindex,nofollow',metaTitle='Ad Studio | Kenya Schools',metaDescription='Create and manage Kenya Schools advertising campaigns.',siteAds=site_ads,adDatetime=ad_datetime_input,isAdStudio=True,startingTier=request.args.get('tier') if request.args.get('tier') in ('screen1','screen2','screen3','screen4') else 'screen1',startingAd=request.args.get('ad_id',''))
 return render_template('admin-ad-studio.html',**ctx)

@app.get('/ad-qr/<int:ad_id>/<int:scene_id>.png')
def ad_scene_qr(ad_id,scene_id):
 with conn() as c:
  row=c.execute('SELECT qr_url FROM site_ad_scenes WHERE id=? AND ad_id=?',(scene_id,ad_id)).fetchone()
 if not row or not row['qr_url']:abort(404)
 image=qrcode.make(row['qr_url'],box_size=6,border=2)
 bio=BytesIO(); image.save(bio,format='PNG'); bio.seek(0)
 response=send_file(bio,mimetype='image/png',max_age=3600,download_name=f'kenya-schools-ad-{ad_id}-{scene_id}.png')
 response.headers['Cache-Control']='public, max-age=3600'
 return response

def admin_action(sql,args,action,typ,rid,detail=''):
 r=admin_guard()
 if r:return r
 with conn() as c:c.execute(sql,args)
 audit(action,typ,rid,detail); return redirect('/admin')
@app.post('/admin/schools/<int:rid>/edit')
def school_edit(rid):
 r=admin_guard()
 if r:return r
 name=safe(request.form.get('name'),180)
 if not name:return error_page('Institution name required','Enter an institution name before saving.')
 category=safe(request.form.get('category'),30) or 'school'
 if category not in ('school','college','university'):
  return error_page('Invalid institution type','Choose school, college / TVET or university.')
 parent_field_present='parent_institution_id' in request.form
 parent_raw=safe(request.form.get('parent_institution_id'),20)
 try: parent_id=int(parent_raw) if parent_raw else None
 except ValueError: return error_page('Invalid parent institution','Choose a valid parent institution or leave the field blank.')
 if not parent_field_present:
  with conn() as c:
   previous_parent=c.execute('SELECT parent_institution_id FROM schools WHERE id=?',(rid,)).fetchone()
  parent_id=previous_parent['parent_institution_id'] if previous_parent else None
 if parent_id==rid:return error_page('Invalid campus relationship','An institution cannot be its own parent.')
 if parent_id:
  with conn() as c:
   if not c.execute('SELECT 1 FROM schools WHERE id=?',(parent_id,)).fetchone():
    return error_page('Parent institution not found','Choose an existing institution as the campus parent.')
 fields={
  'name':name,'category':category,'parent_institution_id':parent_id,
  'campus_name':safe(request.form.get('campus_name'),160),
  'ownership':safe(request.form.get('ownership'),40),'levels':safe(request.form.get('levels'),500),
  'county':safe(request.form.get('county'),80),'town':safe(request.form.get('town'),100),
  'accommodation':safe(request.form.get('accommodation'),60),'gender':safe(request.form.get('gender'),40),
  'curriculum':safe(request.form.get('curriculum'),150),'senior_school_cluster':safe(request.form.get('senior_school_cluster'),2) if safe(request.form.get('senior_school_cluster'),2) in ('C1','C2','C3','C4') else '','fees_range':safe(request.form.get('fees_range'),120),
  'address':safe(request.form.get('address'),300),'latitude':safe_coordinate(request.form.get('latitude'),-5.0,5.5) if safe(request.form.get('latitude'),40) else None,'longitude':safe_coordinate(request.form.get('longitude'),33.5,42.5) if safe(request.form.get('longitude'),40) else None,'phone':safe(request.form.get('phone'),60),'whatsapp':safe(request.form.get('whatsapp'),60),
  'email':safe(request.form.get('email'),160),'website':safe_url(request.form.get('website')),
  'description':safe(request.form.get('description'),3000),'video_url':safe_url(request.form.get('video_url'))
 }
 if bool(safe(request.form.get('latitude'),40)) != bool(safe(request.form.get('longitude'),40)) or (safe(request.form.get('latitude'),40) and fields['latitude'] is None) or (safe(request.form.get('longitude'),40) and fields['longitude'] is None):return error_page('Invalid map coordinates','Enter both a valid latitude and longitude for the campus, or leave both fields blank.')
 media_updates={}; allowed={'image/jpeg':('.jpg','.jpeg'),'image/png':('.png',),'image/webp':('.webp',)}
 def save_uploaded_image(uploaded):
  ext=Path(secure_filename(uploaded.filename)).suffix.lower()
  if uploaded.mimetype not in allowed or ext not in allowed[uploaded.mimetype]:
   raise ValueError('Upload JPG, PNG or WebP images only.')
  uploaded.seek(0,2); size=uploaded.tell(); uploaded.seek(0)
  if size>8*1024*1024:raise ValueError('Each image must be 8MB or smaller.')
  filename=f"{int(time.time()*1000)}-{secrets.token_hex(5)}{ext}"
  uploaded.save(UPLOAD/filename)
  return '/uploads/'+filename
 try:
  for field,column in (('cover_photo','cover_path'),('logo_photo','logo_path')):
   uploaded=request.files.get(field)
   if uploaded and uploaded.filename:media_updates[column]=save_uploaded_image(uploaded)
  gallery_uploads=[]
  for uploaded in request.files.getlist('gallery_photos'):
   if uploaded and uploaded.filename:
    gallery_uploads.append(save_uploaded_image(uploaded))
 except ValueError as exc:return error_page('Image could not be saved',str(exc))
 with conn() as c:
  current=c.execute('SELECT photos_json,logo_path,cover_path FROM schools WHERE id=?',(rid,)).fetchone()
  if not current:return error_page('Institution not found','This institution record no longer exists.',404)
  try:photos=json.loads(current['photos_json'] or '[]')
  except Exception:photos=[]
  if not isinstance(photos,list):photos=[]
  photos=[x for x in photos if isinstance(x,str) and x not in request.form.getlist('remove_photos')]
  removed_photos=request.form.getlist('remove_photos')
  new_cover=media_updates.get('cover_path') or current['cover_path']
  if new_cover and new_cover in removed_photos:
   new_cover=photos[0] if photos else ''
  if media_updates.get('cover_path') and media_updates['cover_path'] not in photos:photos.insert(0,media_updates['cover_path'])
  for photo in gallery_uploads:
   if photo not in photos:photos.append(photo)
  c.execute('UPDATE schools SET name=:name,category=:category,parent_institution_id=:parent_institution_id,campus_name=:campus_name,ownership=:ownership,levels=:levels,county=:county,town=:town,accommodation=:accommodation,gender=:gender,curriculum=:curriculum,senior_school_cluster=:senior_school_cluster,fees_range=:fees_range,address=:address,phone=:phone,whatsapp=:whatsapp,email=:email,website=:website,description=:description,video_url=:video_url,latitude=:latitude,longitude=:longitude,logo_path=:logo_path,cover_path=:cover_path,photos_json=:photos_json,updated_at=:updated_at WHERE id=:id',
   {**fields,'logo_path':media_updates.get('logo_path') or current['logo_path'],'cover_path':new_cover,'photos_json':json.dumps(photos),'updated_at':now(),'id':rid})
 audit('institution_profile_edited','school',rid,name)
 return redirect('/admin/directory?q='+quote_plus(name)+'&saved=1')

def sync_paid_promotion(c, school_id):
 school=c.execute('SELECT status FROM schools WHERE id=?',(school_id,)).fetchone()
 if not school or school['status']!='published': return
 payment=c.execute("SELECT tier,duration_days,paid_at,created_at FROM payment_records WHERE school_id=? AND purpose='Institution promotion' AND status='paid' AND tier IN ('vip','vvip') ORDER BY COALESCE(NULLIF(paid_at,''),created_at) DESC,id DESC LIMIT 1",(school_id,)).fetchone()
 if not payment:
  c.execute("UPDATE schools SET promotion_tier='none',promotion_expires_at='',updated_at=? WHERE id=?",(now(),school_id)); return
 try: days=int(payment['duration_days'] or 30)
 except (TypeError,ValueError): days=30
 if days not in PROMOTION_DURATIONS: days=30
 start_value=payment['paid_at'] or payment['created_at']
 try: start=datetime.fromisoformat(start_value)
 except (TypeError,ValueError): start=datetime.now(timezone.utc)
 if start.tzinfo is None: start=start.replace(tzinfo=timezone.utc)
 expires=(start+timedelta(days=days)).astimezone(timezone.utc)
 if expires<=datetime.now(timezone.utc):
  c.execute("UPDATE schools SET promotion_tier='none',promotion_expires_at='',updated_at=? WHERE id=?",(now(),school_id)); return
 c.execute('UPDATE schools SET promotion_tier=?,promotion_expires_at=?,last_featured_at=?,updated_at=? WHERE id=?',
  (payment['tier'],expires.isoformat(),now(),now(),school_id))

@app.post('/admin/schools/<int:rid>/approve')
def school_approve(rid):
 r=admin_guard()
 if r:return r
 t=now(); exp=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()
 with conn() as c:
  cur=c.execute("UPDATE schools SET status='published',posted_at=?,expires_at=?,last_renewed_at=?,updated_at=? WHERE id=?",(t,exp,t,t,rid))
  if not cur.rowcount:abort(404)
  sync_paid_promotion(c,rid)
 audit('school_approved','school',rid,'Published for 30 days; any paid promotion activated for its selected duration')
 return redirect('/admin/institutions')
@app.post('/admin/schools/<int:rid>/renew')
def school_renew(rid):
 t=now(); exp=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat(); return admin_action("UPDATE schools SET status='published',expires_at=?,last_renewed_at=?,updated_at=? WHERE id=?",(exp,t,t,rid),'school_renewed','school',rid,'Renewed for 30 days')
@app.post('/admin/schools/<int:rid>/promotion')
def school_promotion(rid):
 tier=request.form.get('promotion_tier','none'); tier=tier if tier in ('none','vip','vvip') else 'none'; days=int(request.form.get('duration_days',30)); days=days if days in (30,60,90) else 30; t=now(); exp=(datetime.now(timezone.utc)+timedelta(days=days)).isoformat() if tier!='none' else ''
 return admin_action('UPDATE schools SET promotion_tier=?,promotion_expires_at=?,last_featured_at=?,updated_at=? WHERE id=?',(tier,exp,'',t,rid),'promotion_changed','school',rid,f'{tier} for {days if tier!="none" else 0} days')
@app.post('/admin/schools/<int:rid>/trust')
def school_trust(rid):
 trust=request.form.get('trust_status','unverified'); trust=trust if trust in ('unverified','recognised','official') else 'unverified'; return admin_action('UPDATE schools SET trust_status=?,updated_at=? WHERE id=?',(trust,now(),rid),'trust_status_changed','school',rid,trust)
@app.post('/admin/reviews/<int:rid>/approve')
def review_approve(rid):
 r=admin_guard()
 if r:return r
 with conn() as c:
  cur=c.execute("UPDATE institution_reviews SET status='approved',moderated_at=? WHERE id=?",(now(),rid))
  if cur.rowcount==0:abort(404)
 audit('institution_review_approved','review',rid,'Review approved for public display')
 return redirect('/admin/reviews')

@app.post('/admin/reviews/<int:rid>/reject')
def review_reject(rid):
 r=admin_guard()
 if r:return r
 with conn() as c:
  cur=c.execute("UPDATE institution_reviews SET status='rejected',moderated_at=? WHERE id=?",(now(),rid))
  if cur.rowcount==0:abort(404)
 audit('institution_review_rejected','review',rid,'Review rejected; not shown publicly')
 return redirect('/admin/reviews')

@app.post('/admin/reviews/<int:rid>/restore')
def review_restore(rid):
 r=admin_guard()
 if r:return r
 with conn() as c:
  cur=c.execute("UPDATE institution_reviews SET status='approved',moderated_at=? WHERE id=?",(now(),rid))
  if cur.rowcount==0:abort(404)
 audit('institution_review_restored','review',rid,'Review restored to public display by administrator')
 return redirect('/admin/reviews')

@app.post('/admin/properties/<int:rid>/approve')
def property_approve(rid):return admin_action("UPDATE properties SET status='published' WHERE id=?",(rid,),'property_approved','property',rid)
@app.post('/admin/properties/<int:rid>/hide')
def property_hide(rid):return admin_action("UPDATE properties SET status='hidden' WHERE id=?",(rid,),'property_hidden','property',rid)
@app.post('/admin/backup')
def backup_download():
 r=admin_guard()
 if r:return r
 try:
  dest=create_backup(); audit('database_backup_created','database',None,dest.name); return send_file(dest,as_attachment=True)
 except Exception as e:log_error(e,'/admin/backup'); return error_page('Backup failed','The database backup could not be created. The error has been recorded in the admin error log.',500)
@app.get('/admin/backup/files/<filename>')
def admin_backup_file_download(filename):
 r=admin_required()
 if r:return r
 if not re.fullmatch(r'schools-\d{8}T\d{6}Z\.sqlite',filename):abort(404)
 backup_file=BACKUP/filename
 if not backup_file.is_file():abort(404)
 return send_file(backup_file,as_attachment=True,download_name=filename,mimetype='application/vnd.sqlite3')

@app.post('/admin/screen-recorder')
def admin_screen_recorder_toggle():
 r=admin_guard()
 if r:return r
 enabled='1' if request.form.get('enabled')=='1' else '0'
 with conn() as c:
  c.execute("INSERT INTO site_settings(key,value) VALUES('screen_recorder_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(enabled,))
 audit('screen_recorder_enabled' if enabled=='1' else 'screen_recorder_disabled','settings',None,'Admin changed the screen recorder availability')
 return redirect('/admin/settings#screen-recorder')

@app.post('/admin/settings')
def admin_settings_save():
 r=admin_guard()
 if r:return r
 allowed=('business_name','contact_email','contact_phone','whatsapp','mpesa_paybill','mpesa_till','mpesa_account','payment_instructions','public_address')
 with conn() as c:
  for key in allowed:
   c.execute('INSERT INTO site_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,safe(request.form.get(key),1500)))
 audit('site_settings_updated','settings',None,'Public contact and payment details updated')
 return redirect('/admin/settings')

@app.post('/admin/backup/json')
def backup_json_download():
 r=admin_guard()
 if r:return r
 try:
  from base64 import b64encode
  db=BACKUP/f'export-{secrets.token_hex(5)}.sqlite'
  with conn() as c:
   target=sqlite3.connect(db); c.backup(target); target.close()
  payload={'format':'kenya-schools-backup','version':1,'created_at':now(),'database_base64':b64encode(db.read_bytes()).decode(),'uploads':{}}
  included=0
  for f in UPLOAD.iterdir():
   if f.is_file() and f.stat().st_size<12*1024*1024 and included+f.stat().st_size<=40*1024*1024:
    payload['uploads'][f.name]=b64encode(f.read_bytes()).decode()
    included+=f.stat().st_size
  payload['uploads_note']='Media files over 12MB each or beyond the 40MB total export allowance are omitted.'
  db.unlink(missing_ok=True)
  data=json.dumps(payload,ensure_ascii=False).encode()
  audit('json_backup_created','database',None,'Database and uploaded media exported')
  return send_file(BytesIO(data),mimetype='application/json',as_attachment=True,download_name='kenya-schools-full-backup.json')
 except Exception as e:
  log_error(e,'/admin/backup/json'); return error_page('Backup failed','The JSON backup could not be created.',500)

@app.post('/admin/restore')
def admin_restore():
 r=admin_guard()
 if r:return r
 uploaded_file=request.files.get('backup_file')
 if not uploaded_file or not uploaded_file.filename:return error_page('Choose a backup','Select a SQLite or JSON backup file first.')
 tmp=DATA/f'restore-{secrets.token_hex(6)}.sqlite'
 rollback=None
 swapped=False
 finalized=False
 try:
  raw=uploaded_file.read()
  media_files=[]
  if uploaded_file.filename.lower().endswith('.json'):
   from base64 import b64decode
   payload=json.loads(raw.decode('utf-8'))
   if payload.get('format')!='kenya-schools-backup' or payload.get('version')!=1:raise ValueError('Unrecognised backup format')
   tmp.write_bytes(b64decode(payload['database_base64'],validate=True))
   for name,encoded in (payload.get('uploads',{}) or {}).items():
    safe_name=secure_filename(name)
    if safe_name and len(safe_name)<180:
     content=b64decode(encoded,validate=True)
     if len(content)<=12*1024*1024:media_files.append((safe_name,content))
  else:
   tmp.write_bytes(raw)

  # Validate the uploaded source before touching the live database.
  source=sqlite3.connect(tmp,timeout=30)
  try:
   source_integrity=source.execute('PRAGMA integrity_check').fetchone()[0]
   source_tables={row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  finally:
   source.close()
  if source_integrity!='ok' or not {'schools','properties','enquiries'}.issubset(source_tables):
   raise ValueError('Backup is not a valid Kenya Schools database')

  # Migrate the staged copy using the exact same complete migration function
  # used at application startup. The old implementation replaced the live DB
  # first and applied only a partial list of migrations, which left columns
  # such as enquiries.deleted_at missing and made /admin return HTTP 500.
  staged=sqlite3.connect(tmp,timeout=30)
  staged.row_factory=sqlite3.Row
  staged.execute('PRAGMA foreign_keys=ON')
  staged.execute('PRAGMA busy_timeout=30000')
  try:
   migrate_schema(staged)
   staged.commit()
   staged.execute('PRAGMA wal_checkpoint(TRUNCATE)')
   staged.execute('PRAGMA journal_mode=DELETE')
   staged.commit()
   migrated_integrity=staged.execute('PRAGMA integrity_check').fetchone()[0]
   migrated_tables={row[0] for row in staged.execute("SELECT name FROM sqlite_master WHERE type='table'")}
   required_columns={
    'schools':{'photos_json','whatsapp','manual_featured_rank','promotion_expires_at','requested_tier','requested_duration_days'},
    'enquiries':{'deleted_at'},
    'contact_messages':{'deleted_at'},
    'portal_enquiries':{'tracking_code','access_token_hash','requirements_json','quote_breakdown_json','quote_total','deposit_amount','deposit_paid_at','portal_status','progress_note','portal_url','updated_at','deleted_at'},
    'site_ads':{'placement','video_path','sort_order','active'},
    'payment_records':{'school_id','referral_id','duration_days','paid_at','portal_enquiry_id'},
   }
   if migrated_integrity!='ok':raise ValueError('The migrated backup did not pass SQLite integrity validation')
   expected_tables={'schools','properties','enquiries','admin_errors','site_ads','site_ad_clicks','site_ad_versions','site_ad_impressions','school_claim_requests','message_thread_replies','message_access','referral_partners','school_referrals','referral_rewards'}
   if not expected_tables.issubset(migrated_tables):
    raise ValueError('The backup is missing required Kenya Schools application tables')
   for table,expected in required_columns.items():
    actual={row['name'] for row in staged.execute(f'PRAGMA table_info("{table}")')}
    missing=expected-actual
    if missing:raise ValueError(f'Backup migration is incomplete for {table}: {", ".join(sorted(missing))}')
  finally:
   staged.close()

  # Keep a rollback copy and swap only after the staged database is completely
  # migrated and validated. The lock prevents other request threads opening
  # the database during the short atomic replacement. Filesystem sessions and
  # the persistent signing key are deliberately not touched, so admin stays in.
  with DB_LOCK:
   rollback=create_backup()
   with conn() as current:
    current.execute('PRAGMA wal_checkpoint(TRUNCATE)')
   Path(str(DB)+'-wal').unlink(missing_ok=True)
   Path(str(DB)+'-shm').unlink(missing_ok=True)
   os.replace(tmp,DB)
   swapped=True
   with conn() as restored:
    restored.execute('PRAGMA journal_mode=WAL')
    check=restored.execute('PRAGMA integrity_check').fetchone()[0]
    if check!='ok':raise ValueError('Restored database failed its final integrity check')
  finalized=True

  # The database is now committed. Media is restored separately; a failed
  # optional media copy must never undo a sound database restore.
  for name,content in media_files:
   try:(UPLOAD/name).write_bytes(content)
   except OSError as media_error:log_error(media_error,'/admin/restore-media')
  try:
   audit('database_restored','database',None,f'Restored from {uploaded_file.filename}; pre-restore copy {rollback.name}')
  except Exception:
   app.logger.exception('Database restored, but its audit event could not be written')
  return redirect('/admin?restored=1')
 except Exception as e:
  tmp.unlink(missing_ok=True)
  # Never leave the service on a failed replacement. Restore the pre-restore
  # database file and keep the existing upload directory and admin session.
  if swapped and not finalized and rollback and rollback.exists():
   try:
    with DB_LOCK:
     Path(str(DB)+'-wal').unlink(missing_ok=True)
     Path(str(DB)+'-shm').unlink(missing_ok=True)
     shutil.copy2(rollback,DB)
   except Exception as rollback_error:
    app.logger.exception('Automatic database rollback failed: %s',rollback_error)
  log_error(e,'/admin/restore')
  app.logger.exception('Database restore rejected; existing live data retained')
  return error_page('Restore not completed','The backup could not be safely restored. Your previous database and admin session have been kept. Check the admin error log or contact support.',400)

@app.post('/admin/payments/<int:rid>/update')
def admin_payment_update(rid):
 r=admin_guard()
 if r:return r
 status=safe(request.form.get('status'),30)
 if status not in ('awaiting_quote','awaiting_payment','paid','rejected','refunded','awaiting_review'):return error_page('Invalid payment status','Choose a valid payment status.')
 amount=safe(request.form.get('amount'),80); reference=safe(request.form.get('reference'),120); notes=safe(request.form.get('notes'),500)
 if status=='paid':
  try: paid_amount=float(amount.replace(',',''))
  except (TypeError,ValueError):paid_amount=0
  if paid_amount<=0 or not reference:return error_page('Payment confirmation incomplete','To mark a payment as paid, enter the confirmed amount and the M-PESA transaction reference or other verifiable receipt number.')
 with conn() as c:
  payment=c.execute('SELECT * FROM payment_records WHERE id=?',(rid,)).fetchone()
  if not payment:abort(404)
  if status=='paid' and payment['purpose']=='Institution promotion' and payment['tier'] in ('vip','vvip'):
   expected=promotion_price(payment['tier'],payment['duration_days'] or 30)
   if expected is None:
    return error_page('Invalid advert duration','This advert has an invalid term. Recreate the payment record using 30, 60 or 90 days.')
   if round(paid_amount,2)!=float(expected):
    return error_page('Advert amount does not match the selected package',f"This {payment['tier'].upper()} advert is priced at KES {expected:,.0f} for {int(payment['duration_days'] or 30)} days. Confirm the exact amount received before marking it paid.")
  if status=='paid' and payment['purpose']=='School portal development' and payment['portal_enquiry_id']:
   portal_check=c.execute('SELECT deposit_amount FROM portal_enquiries WHERE id=?',(payment['portal_enquiry_id'],)).fetchone()
   if portal_check and portal_check['deposit_amount'] is not None and round(paid_amount,2)!=float(portal_check['deposit_amount']):
    return error_page('Deposit amount does not match the quote',f"The initial portal deposit is KES {int(portal_check['deposit_amount']):,}. Confirm that exact amount before marking it paid.")
  paid_at=((payment['paid_at'] or now()) if payment['status']=='paid' else now()) if status=='paid' else (payment['paid_at'] or '')
  c.execute('UPDATE payment_records SET status=?,amount=?,reference=?,notes=?,paid_at=? WHERE id=?',(status,amount,reference,notes,paid_at,rid))
  if payment['school_id'] and payment['purpose']=='Institution promotion':
   sync_paid_promotion(c,payment['school_id'])
  if payment['purpose']=='School portal development' and payment['portal_enquiry_id']:
   portal=c.execute('SELECT id,portal_status FROM portal_enquiries WHERE id=?',(payment['portal_enquiry_id'],)).fetchone()
   if portal and status=='paid':
    c.execute('UPDATE portal_enquiries SET deposit_paid_at=?,updated_at=? WHERE id=?',(paid_at,now(),portal['id']))
    if portal['portal_status'] in ('approved','awaiting_payment'):
     c.execute("UPDATE portal_enquiries SET portal_status='design',progress_note=?,updated_at=? WHERE id=?",('Initial deposit confirmed. Design and planning can now begin.',now(),portal['id']))
     c.execute("INSERT INTO message_thread_replies(message_type,message_id,sender_type,reply_text,created_at) VALUES('portal',?,'admin',?,?)",(portal['id'],'Initial deposit confirmed. Your project is now in design and planning.',now()))
   elif portal and status=='refunded':
    c.execute("UPDATE portal_enquiries SET deposit_paid_at='',portal_status='on_hold',progress_note=?,updated_at=? WHERE id=?",('A payment reversal was recorded. Work is paused pending administrator review.',now(),portal['id']))
  if status=='refunded' and payment['referral_id']:
   reward=c.execute('SELECT id,status FROM referral_rewards WHERE referral_id=?',(payment['referral_id'],)).fetchone()
   if reward:
    new_status='reversal_review' if reward['status']=='paid' else 'void'
    c.execute('UPDATE referral_rewards SET status=?,notes=? WHERE id=?',(new_status,'The qualifying advert payment was refunded; administrator review required.',reward['id']))
   c.execute("UPDATE school_referrals SET status='registered',converted_at='' WHERE id=?",(payment['referral_id'],))
  elif status=='paid' and payment['purpose']=='Institution promotion' and payment['tier'] in ('vip','vvip') and payment['referral_id']:
   existing=c.execute('SELECT id,payment_record_id,status FROM referral_rewards WHERE referral_id=?',(payment['referral_id'],)).fetchone()
   earned=now(); available=(datetime.now(timezone.utc)+timedelta(days=7)).isoformat()
   if not existing:
    c.execute("INSERT INTO referral_rewards(referral_id,payment_record_id,amount_kes,status,earned_at,available_at,notes) VALUES(?,?,?,?,?,?,?)",(payment['referral_id'],rid,1000,'pending_clearance',earned,available,'Eligible after seven days, provided the advert payment is not refunded or reversed.'))
   elif existing['status']=='void' and existing['payment_record_id']!=rid:
    c.execute("UPDATE referral_rewards SET payment_record_id=?,amount_kes=1000,status='pending_clearance',earned_at=?,available_at=?,paid_at='',payout_reference='',notes=? WHERE id=?",(rid,earned,available,'A new eligible advert payment replaced a previously refunded payment; seven-day clearance restarted.',existing['id']))
   c.execute("UPDATE school_referrals SET status='converted',converted_at=? WHERE id=?",(now(),payment['referral_id']))
 audit('payment_record_updated','payment',rid,status)
 if status=='paid' and payment['referral_id']:audit('referral_reward_qualified','referral',payment['referral_id'],'KES 1,000 platform-funded reward; seven-day clearance started')
 if status=='refunded' and payment['referral_id']:audit('referral_reward_reviewed','referral',payment['referral_id'],'Qualifying advert refunded; reward voided or flagged for reversal review')
 return redirect('/admin/referrals')

@app.post('/admin/referrals/<int:rid>/advert-payment')
def referral_advert_payment_create(rid):
 r=admin_guard()
 if r:return r
 tier=request.form.get('tier','vip')
 if tier not in ('vip','vvip'):return error_page('Invalid advert package','Choose VIP or VVIP for an eligible paid promotion.')
 try: days=int(request.form.get('duration_days','30'))
 except (TypeError,ValueError):days=30
 if days not in PROMOTION_DURATIONS:days=30
 amount=promotion_price(tier,days)
 with conn() as c:
  referral=c.execute("SELECT sr.*,s.owner_account_id,s.name FROM school_referrals sr JOIN schools s ON s.id=sr.school_id WHERE sr.id=? AND sr.status='registered'",(rid,)).fetchone()
  if not referral:abort(404)
  existing=c.execute("SELECT id FROM payment_records WHERE referral_id=? AND purpose='Institution promotion' AND status NOT IN ('rejected','refunded') LIMIT 1",(rid,)).fetchone()
  if existing:return error_page('Advert payment already exists','This referred institution already has an open or confirmed advert payment record. Update that record in the Payments section instead.')
  c.execute("INSERT INTO payment_records(account_id,school_id,referral_id,purpose,tier,duration_days,amount,status,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",(referral['owner_account_id'],referral['school_id'],rid,'Institution promotion',tier,days,str(amount),'awaiting_payment',f'{tier.upper()} · {days} days · KES {amount:,}. Confirm the exact payment reference before marking paid.',now()))
 audit('referral_advert_payment_created','referral',rid,f'{tier} advert payment record created for {referral["name"]}')
 return redirect('/admin/payments')

@app.post('/admin/referral-rewards/<int:rid>/pay')
def referral_reward_pay(rid):
 r=admin_guard()
 if r:return r
 payout_ref=safe(request.form.get('payout_reference'),120)
 if not payout_ref:return error_page('Payout reference required','Enter the M-PESA transaction code or verifiable payout reference before marking a reward paid.')
 with conn() as c:
  reward=c.execute('SELECT * FROM referral_rewards WHERE id=?',(rid,)).fetchone()
  if not reward:abort(404)
  if reward['status']=='pending_clearance' and reward['available_at']<=now():c.execute("UPDATE referral_rewards SET status='payable' WHERE id=?",(rid,))
  reward=c.execute('SELECT * FROM referral_rewards WHERE id=?',(rid,)).fetchone()
  if reward['status']!='payable':return error_page('Reward is not payable yet','Only rewards that have completed the seven-day clearance period can be paid.')
  c.execute("UPDATE referral_rewards SET status='paid',paid_at=?,payout_reference=? WHERE id=?",(now(),payout_ref,rid))
 audit('referral_reward_paid','referral_reward',rid,'KES 1,000 paid; reference '+payout_ref)
 return redirect('/admin/referrals')

@app.post('/admin/referrers/<int:rid>/status')
def referral_partner_status(rid):
 r=admin_guard()
 if r:return r
 status=request.form.get('status','paused')
 if status not in ('active','paused'):return error_page('Invalid referral status','Choose active or paused.')
 with conn() as c:c.execute('UPDATE referral_partners SET status=? WHERE id=?',(status,rid))
 audit('referral_partner_status_changed','referrer',rid,status)
 return redirect('/admin/referrals')

@app.post('/admin/errors/clear')
def clear_errors():return admin_action('DELETE FROM admin_errors',(),'admin_error_log_cleared','admin',None)
@app.get('/sitemap.xml')
def sitemap():
 # Fetch all data before leaving the SQLite connection context. The old handler
 # continued querying the cursor afterwards, causing 'Cannot operate on a closed database'.
 t=now()
 with conn() as c:
  rows=[dict(r) for r in c.execute("SELECT name,slug,updated_at,logo_path,cover_path,photos_json FROM schools WHERE status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) ORDER BY slug",(t,)).fetchall()]
  counties=[r[0] for r in c.execute("SELECT county FROM schools WHERE status='published' AND category='school' AND county<>'' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) GROUP BY county HAVING COUNT(*)>=3 ORDER BY county",(t,)).fetchall()]
  county_kind_pages=[]
  for county in counties:
   for kind,condition in [('private',"ownership='Private'"),('public',"ownership='Public'"),('boarding',"accommodation LIKE '%Boarding%'")]:
    count=c.execute(f"SELECT COUNT(*) FROM schools WHERE status='published' AND category='school' AND lower(county)=lower(?) AND (expires_at='' OR expires_at IS NULL OR expires_at>?) AND {condition}",(county,t)).fetchone()[0]
    if count>=3:county_kind_pages.append(f'/{kind}-schools-in-{slugify(county)}')
  category_counts={r['category']:r['n'] for r in c.execute("SELECT category,COUNT(*) AS n FROM schools WHERE status='published' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) GROUP BY category",(t,)).fetchall()}
  international_count=c.execute("SELECT COUNT(*) FROM schools WHERE status='published' AND category='school' AND (expires_at='' OR expires_at IS NULL OR expires_at>?) AND (lower(levels) LIKE '%international%' OR lower(curriculum) LIKE '%international%' OR lower(name) LIKE '%international%')",(t,)).fetchone()[0]
 fixed=['/','/schools','/shule-za-kenya','/map','/advertise','/school-portal','/about','/privacy','/contact','/help','/opportunities-abroad','/opportunities-abroad/listings']+[('/opportunities-abroad/'+d['slug']) for d in GLOBAL_DESTINATIONS]
 if international_count>=3:fixed.append('/international-schools-in-kenya')
 for category in ('school','college','university'):
  if category_counts.get(category,0)>=3:fixed.append('/directory/'+category)
 fixed += [f'/schools-in-{slugify(x)}' for x in counties]
 fixed += [f'/shule-za-{slugify(x)}' for x in counties]
 fixed += county_kind_pages
 origin=current_site(); entries=[]
 for path in fixed:
  entries.append('<url><loc>'+xml_escape(origin+path)+'</loc></url>')
 for r in rows:
  page_url=origin+'/school/'+r['slug']
  try:gallery=json.loads(r.get('photos_json') or '[]')
  except Exception:gallery=[]
  candidates=[]
  for item in [r.get('logo_path'),r.get('cover_path')]+(gallery if isinstance(gallery,list) else []):
   if item and item not in candidates and not str(item).endswith('/school-hero.webp'):candidates.append(item)
  image_xml=''.join('<image:image><image:loc>'+xml_escape(public_image_url(photo,origin))+'</image:loc></image:image>' for photo in candidates[:12])
  lastmod=(r.get('updated_at') or '')[:10]
  lastmod_xml='<lastmod>'+xml_escape(lastmod)+'</lastmod>' if re.match(r'^\d{4}-\d{2}-\d{2}$',lastmod) else ''
  entries.append('<url><loc>'+xml_escape(page_url)+'</loc>'+lastmod_xml+image_xml+'</url>')
 flags=global_service_flags()
 for offer in public_global_offers():
  entries.append('<url><loc>'+xml_escape(origin+'/global-opportunity/'+str(offer['id']))+'</loc></url>')
 xml='<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'+''.join(entries)+'</urlset>'
 return app.response_class(xml,mimetype='application/xml')
@app.get('/robots.txt')
def robots():
 rules=(f'User-agent: *\n'
        'Allow: /\n'
        'Disallow: /admin\n'
        'Disallow: /admin/\n'
        'Disallow: /school-owner\n'
        f'Sitemap: {current_site()}/sitemap.xml\n')
 response=app.response_class(rules,status=200,mimetype='text/plain')
 response.headers['Cache-Control']='public, max-age=300'
 return response
@app.get('/llms.txt')
def llms_txt():
 origin=current_site()
 lines=[
  '# Kenya Schools',
  '',
  '> Kenya-focused directory of schools, colleges, TVET institutions and universities, with a supervised Global Opportunities information service.',
  '',
  '## Study abroad, scholarships and overseas work information',
  '',
  f'- [Study and Work Abroad hub]({origin}/opportunities-abroad) — Kenya-focused destination guidance and private interest registration for people researching international education, scholarships and overseas work information.',
  'This section is intended for Kenyan students, graduates, skilled applicants and families researching study abroad, international universities, scholarship opportunities and overseas employment information.',
  'Destination guides currently cover the United Kingdom, United States, Canada, Australia, New Zealand, Ireland, South Africa, Germany, France, Italy and Türkiye.',
  'Public opportunity listings are conditional: study and scholarship items appear only when the study-service authorisation control is active; overseas employment items appear only when the employment-service authorisation control is active. Every public listing is manually reviewed and should link to an official institution, scholarship provider, employer or government source.',
  'Provider submissions and imported feed items are private drafts until reviewed. No admission, scholarship, employment offer, salary, work permit or visa outcome is guaranteed. An interest profile is not an application to a university, employer or immigration authority.',
  'For current course entry requirements, tuition, living costs, funding terms, deadlines, work eligibility and visa rules, confirm details with the relevant official institution, employer or government authority.',
  '',
  '## Main pages',
  '',
  f'- [Global Opportunities]({origin}/opportunities-abroad)',
  f'- [Public verified listings]({origin}/opportunities-abroad/listings)',
  f'- [Partner verification information]({origin}/opportunities-abroad/partner)',
  f'- [Privacy notice]({origin}/privacy)',
  '',
  '## Destination pages',
  '',
 ]
 for d in GLOBAL_DESTINATIONS:
  lines.append(f"- [{d['name']}]({origin}/opportunities-abroad/{d['slug']})")
 lines += ['', '## Current public opportunities', '']
 for offer in public_global_offers()[:100]:
  lines.append(f"- [{offer['title']}]({origin}/global-opportunity/{offer['id']}) — {offer['opportunity_type']}, {offer['country']}; official application: {offer['official_url']}")
 if not public_global_offers():lines.append('- No public verified opportunities are currently listed.')
 lines += ['', '## Source and accuracy', '', 'Use the individual opportunity page and its official source link as the authority for requirements, fees, deadlines and application procedures. Treat destination guidance as general information, not immigration, legal or admissions advice.', '']
 response=app.response_class('\n'.join(lines),status=200,mimetype='text/plain')
 response.headers['Cache-Control']='public, max-age=900'
 return response

@app.get('/uploads/<path:name>')
def uploaded(name):return send_from_directory(UPLOAD,name)
@app.errorhandler(404)
def not_found(e):return page('error',title='Page not found',message='The page may have moved, or the address may be incorrect.'),404
@app.errorhandler(405)
def method_not_allowed(e):
 return app.response_class('Method Not Allowed',status=405,mimetype='text/plain')
@app.errorhandler(413)
def too_large(e):return error_page('Upload too large','The uploaded file is too large.',413)
@app.errorhandler(Exception)
def unhandled(e):
 if isinstance(e, (KeyboardInterrupt,SystemExit)):raise e
 log_error(e,request.path); return error_page('Something went wrong','Something went wrong while processing your request. Please try again.',500)

if __name__=='__main__':app.run(host='0.0.0.0',port=PORT)
