import os
import json
import time
import random
import requests
import subprocess
import re
from pathlib import Path

raw_token = os.getenv("IG_ACCESS_TOKEN", "")
clean_token = "".join(raw_token.split())

CONFIG = {
    "instagram_business_id": str(os.getenv("IG_BUSINESS_ID", "17841449823313081")).strip(),
    "facebook_page_id": str(os.getenv("FB_PAGE_ID", "112499011225906")).strip(),
    "page_access_token": clean_token,
    "instagram_username": str(os.getenv("IG_USERNAME", "oceanwikipedia")).strip(),
    "api_version": "v19.0"
}

TARGET_ACCOUNTS = [
    "schmidtocean",
    "oceanstatement",
    "mbari_news",
    "montereybayaquarium",
    "oceanwikipedia"
]

BASE_URL = f"https://graph.facebook.com/{CONFIG['api_version']}"
RECYCLE_COOLDOWN_DAYS = 25  # Re-post eligible after 25 days cooldown


def send_telegram_alert(message):
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not tg_token or not tg_chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        requests.post(url, data={
            "chat_id": tg_chat_id,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": "false"
        }, timeout=10)
        print("[+] Telegram alert notification delivered!")
    except Exception as e:
        print(f"[!] Warning sending Telegram alert: {e}")

def clean_old_files(days=2):
    cutoff = time.time() - (days * 86400)
    for folder in ["temp", "content"]:
        p = Path(folder)
        if p.exists():
            for f in p.glob("*"):
                if f.is_file() and f.suffix.lower() not in [".py", ".json", ".txt", ".md", ".yml", ".yaml"]:
                    if f.stat().st_mtime < cutoff:
                        try:
                            f.unlink()
                            print(f"[Cleanup] Removed old temporary media: {f.name}")
                        except Exception:
                            pass

def get_verified_instagram_id():
    configured_id = str(CONFIG.get("instagram_business_id", "")).strip()
    token = CONFIG.get("page_access_token", "").strip()
    
    if configured_id == "17841449823313081":
        return configured_id
        
    if configured_id:
        try:
            res = requests.get(
                f"{BASE_URL}/{configured_id}",
                params={"fields": "instagram_business_account", "access_token": token},
                timeout=15
            ).json()
            if "instagram_business_account" in res and "id" in res["instagram_business_account"]:
                resolved_id = res["instagram_business_account"]["id"]
                print(f"[+] Auto-resolved connected Instagram Business Account ID: {resolved_id}")
                return resolved_id
        except Exception as e:
            print(f"[!] Warning resolving IG ID from configured ID: {e}")
            
    return "17841449823313081"

def upload_and_publish_reel_resumable(video_path, caption):
    """
    Direct Resumable Binary Upload to Meta's rupload.facebook.com.
    Zero third-party file host dependency (no catbox, no tmpfiles).
    """
    ig_id = get_verified_instagram_id()
    token = "".join(CONFIG["page_access_token"].split())
    file_size = os.path.getsize(video_path)
    
    print(f"[*] Target Instagram Business ID: {ig_id}")
    print(f"[*] Step 1: Initializing Resumable Upload session for {file_size} bytes...")
    init_url = f"{BASE_URL}/{ig_id}/media"
    init_res = requests.post(init_url, data={
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": caption,
        "access_token": token
    }).json()
    
    if "id" not in init_res:
        raise Exception(f"Failed to initialize resumable upload session: {init_res}")
        
    container_id = init_res["id"]
    upload_uri = init_res.get("uri", f"https://rupload.facebook.com/ig-api-upload/{CONFIG['api_version']}/{container_id}")
    print(f"[+] Container ID: {container_id}")
    print(f"[+] Direct Meta Upload URI: {upload_uri}")
    
    print(f"[*] Step 2: Streaming video binary directly to Meta servers (rupload.facebook.com)...")
    headers = {
        "Authorization": f"OAuth {token}",
        "offset": "0",
        "file_size": str(file_size),
        "Content-Type": "application/octet-stream"
    }
    
    with open(video_path, "rb") as f:
        upload_res = requests.post(upload_uri, headers=headers, data=f, timeout=300)
        
    if upload_res.status_code not in [200, 201]:
        raise Exception(f"Meta binary upload failed (HTTP {upload_res.status_code}): {upload_res.text}")
    print("[+] Video bytes successfully accepted by Meta servers!")
    
    print("[*] Step 3: Waiting for Meta container processing...")
    status_url = f"{BASE_URL}/{container_id}?fields=status_code,status&access_token={token}"
    for i in range(45):
        time.sleep(5)
        st = requests.get(status_url).json()
        code = st.get("status_code")
        print(f"    Status Check {i+1}: {code}")
        if code == "FINISHED":
            break
        elif code == "ERROR":
            raise Exception(f"Instagram media processing error: {st}")
    else:
        print("[!] Warning: Container timed out waiting for FINISHED, attempting publish anyway...")
        
    print("[*] Step 4: Publishing Reel live to Instagram...")
    pub_url = f"{BASE_URL}/{ig_id}/media_publish"
    pub_res = requests.post(pub_url, data={
        "creation_id": container_id,
        "access_token": token
    }).json()
    
    if "id" in pub_res:
        print(f"[🎉 SUCCESS] Reel published live on Instagram! Media ID: {pub_res['id']}")
        return pub_res["id"]
    raise Exception(f"Publish failed: {pub_res}")

def publish_facebook_reel(video_path, caption):
    """
    Direct Facebook Page Reels Upload via Meta video_reels API.
    Zero third-party hosts.
    """
    page_id = CONFIG.get("facebook_page_id", "112499011225906")
    token = "".join(CONFIG["page_access_token"].split())
    file_size = os.path.getsize(video_path)
    
    print(f"\n[*] --- Publishing Reel to Facebook Page ({page_id}) ---")
    print(f"[*] Step 1: Initializing Facebook Reel session...")
    init_res = requests.post(
        f"{BASE_URL}/{page_id}/video_reels",
        data={
            "upload_phase": "start",
            "access_token": token
        }
    ).json()
    
    if "video_id" not in init_res or "upload_url" not in init_res:
        print(f"[!] Facebook Reel init failed: {init_res}")
        if "pages_manage_posts" in str(init_res):
            print("[!] Note: Your Access Token needs 'pages_manage_posts' permission to publish on Facebook Page.")
        return None
        
    video_id = init_res["video_id"]
    upload_url = init_res["upload_url"]
    print(f"[+] Facebook Video ID: {video_id}")
    print(f"[+] Upload URL: {upload_url[:50]}...")
    
    print(f"[*] Step 2: Uploading video binary ({file_size} bytes) to Facebook...")
    headers = {
        "Authorization": f"OAuth {token}",
        "offset": "0",
        "file_size": str(file_size),
        "Content-Type": "application/octet-stream"
    }
    with open(video_path, "rb") as f:
        upload_res = requests.post(upload_url, headers=headers, data=f, timeout=300)
        
    print(f"    Upload response: HTTP {upload_res.status_code}")
    
    print(f"[*] Step 3: Publishing Facebook Reel live...")
    finish_res = requests.post(
        f"{BASE_URL}/{page_id}/video_reels",
        data={
            "upload_phase": "finish",
            "access_token": token,
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption
        }
    ).json()
    
    if finish_res.get("success"):
        print(f"[🎉 SUCCESS] Facebook Reel published live! Video ID: {video_id}")
        return video_id
    else:
        print(f"[!] Facebook finish returned: {finish_res}")
        return None

def publish_video_story_resumable(video_path):
    """
    Direct Resumable Binary Upload for Instagram Video Stories via rupload.facebook.com.
    """
    ig_id = get_verified_instagram_id()
    token = "".join(CONFIG["page_access_token"].split())
    file_size = os.path.getsize(video_path)

    print(f"[*] Target Instagram Business ID for Video Story: {ig_id}")
    print(f"[*] Step 1: Initializing Resumable Story Upload ({file_size} bytes)...")
    init_res = requests.post(
        f"{BASE_URL}/{ig_id}/media",
        data={
            "media_type": "STORIES",
            "upload_type": "resumable",
            "access_token": token
        }
    ).json()

    if "id" not in init_res:
        raise Exception(f"Failed to initialize resumable Story upload: {init_res}")

    container_id = init_res["id"]
    upload_uri = init_res.get("uri", f"https://rupload.facebook.com/ig-api-upload/{CONFIG['api_version']}/{container_id}")
    print(f"[+] Story Container ID: {container_id}")

    print("[*] Step 2: Streaming Story video binary to Meta servers...")
    headers = {
        "Authorization": f"OAuth {token}",
        "offset": "0",
        "file_size": str(file_size),
        "Content-Type": "application/octet-stream"
    }
    with open(video_path, "rb") as f:
        upload_res = requests.post(upload_uri, headers=headers, data=f, timeout=300)

    if upload_res.status_code not in [200, 201]:
        raise Exception(f"Meta Story binary upload failed (HTTP {upload_res.status_code}): {upload_res.text}")
    print("[+] Story video bytes accepted by Meta servers!")

    print("[*] Step 3: Waiting for Story container processing...")
    status_url = f"{BASE_URL}/{container_id}?fields=status_code,status&access_token={token}"
    for i in range(45):
        time.sleep(5)
        st = requests.get(status_url).json()
        code = st.get("status_code")
        print(f"    Story Status Check {i+1}: {code}")
        if code == "FINISHED":
            break
        elif code == "ERROR":
            raise Exception(f"Instagram Story processing error: {st}")

    print("[*] Step 4: Publishing Video Story live to Instagram...")
    pub_res = requests.post(
        f"{BASE_URL}/{ig_id}/media_publish",
        data={"creation_id": container_id, "access_token": token}
    ).json()

    if "id" in pub_res:
        print(f"[🎉 SUCCESS] Video Story published live! Media ID: {pub_res['id']}")
        return pub_res["id"]
    raise Exception(f"Story publish failed: {pub_res}")

def publish_story(media_url, is_video=False):
    ig_id = get_verified_instagram_id()
    token = CONFIG["page_access_token"]
    
    print("[*] Creating Story container...")
    url = f"{BASE_URL}/{ig_id}/media"
    data = {
        "media_type": "STORIES",
        "access_token": token
    }
    if is_video:
        data["video_url"] = media_url
    else:
        data["image_url"] = media_url
        
    res = requests.post(url, data=data).json()
    if "id" not in res:
        raise Exception(f"Failed to create Story container: {res}")
        
    container_id = res["id"]
    print(f"[+] Story Container ID: {container_id}")
    
    if is_video:
        status_url = f"{BASE_URL}/{container_id}?fields=status_code&access_token={token}"
        for _ in range(30):
            time.sleep(5)
            st = requests.get(status_url).json()
            if st.get("status_code") == "FINISHED":
                break
    else:
        time.sleep(4)
        
    pub_url = f"{BASE_URL}/{ig_id}/media_publish"
    pub_res = requests.post(pub_url, data={
        "creation_id": container_id,
        "access_token": token
    }).json()
    
    if "id" in pub_res:
        print(f"[🎉 SUCCESS] Story published live! Media ID: {pub_res['id']}")
        return pub_res["id"]
    raise Exception(f"Publish failed: {pub_res}")

def extract_shortcode(url_or_code):
    m = re.search(r'/reel/([A-Za-z0-9_-]+)', str(url_or_code)) or re.search(r'/p/([A-Za-z0-9_-]+)', str(url_or_code))
    if m:
        return m.group(1)
    return str(url_or_code).strip().strip('/')

def is_already_posted(url, history):
    sc = extract_shortcode(url)
    if url in history or sc in history:
        return True
    for h_entry in history:
        if extract_shortcode(h_entry) == sc:
            return True
    return False

def load_post_history():
    history_file = Path("post_history.json")
    if history_file.exists():
        try:
            with open(history_file, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
                elif isinstance(data, list):
                    now = int(time.time())
                    res = {}
                    for u in data:
                        res[u] = now
                        res[extract_shortcode(u)] = now
                    return res
        except Exception:
            return {}
    return {}

def record_posted_url(url):
    history = load_post_history()
    now = int(time.time())
    sc = extract_shortcode(url)
    history[url] = now
    history[f"https://www.instagram.com/reel/{sc}/"] = now
    history[sc] = now
    with open("post_history.json", "w", encoding="utf-8") as f:
        json.dump(history, f, indent=2)

def load_curated_vault():
    vault_file = Path("curated_vault.json")
    if vault_file.exists():
        try:
            with open(vault_file, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception as e:
            print(f"[!] Warning reading curated_vault.json: {e}")
    return {}

def select_candidate_reel(exclude_urls=None):
    """
    Selects a viral reel rotating across all 8 target accounts:
    1. Highest priority: A reel that has never been posted.
    2. Recycle policy: If all reels were posted, pick ones where cooldown >= 25 days.
    Never picks hardcoded duplicates.
    """
    if exclude_urls is None:
        exclude_urls = set()
        
    vault = load_curated_vault()
    history = load_post_history()
    current_time = time.time()
    cooldown_seconds = RECYCLE_COOLDOWN_DAYS * 86400
    
    print(f"[*] Post history count: {len(history)} entries")
    
    unique_sc_count = len({extract_shortcode(k) for k in history})
    offset = unique_sc_count % len(TARGET_ACCOUNTS)
    accounts = TARGET_ACCOUNTS[offset:] + TARGET_ACCOUNTS[:offset]
    
    # Pass 1: Fresh, unposted reels (strictly oldest-to-newest)
    for acc in accounts:
        reels = vault.get(acc, [])
        for r in reels:
            if r not in exclude_urls and not is_already_posted(r, history):
                print(f"[+] Selected oldest unposted reel from @{acc}: {r}")
                return r, acc
                
    # Pass 2: Cooldown recycling (>= 25 days)
    print(f"[*] All reels in vault have been posted. Evaluating 25-day cooldown recycling...")
    eligible_recycled = []
    for acc in accounts:
        reels = vault.get(acc, [])
        for r in reels:
            if r in exclude_urls:
                continue
            sc = extract_shortcode(r)
            last_posted = history.get(r, history.get(sc, 0))
            if (current_time - last_posted) >= cooldown_seconds:
                eligible_recycled.append((r, acc, last_posted))
                
    if eligible_recycled:
        eligible_recycled.sort(key=lambda x: x[2])
        chosen = eligible_recycled[0]
        days_ago = (current_time - chosen[2]) / 86400
        print(f"[+] Recycling top viral reel from @{chosen[1]} (posted {days_ago:.1f} days ago): {chosen[0]}")
        return chosen[0], chosen[1]
        
    # Pass 3: Fallback if cooldown not elapsed yet (pick least recently posted)
    fallback_list = []
    for acc in accounts:
        reels = vault.get(acc, [])
        for r in reels:
            if r in exclude_urls:
                continue
            sc = extract_shortcode(r)
            last_posted = history.get(r, history.get(sc, 0))
            fallback_list.append((r, acc, last_posted))
            
    if fallback_list:
        fallback_list.sort(key=lambda x: x[2])
        return fallback_list[0][0], fallback_list[0][1]

    raise Exception("No candidate reel could be selected from curated vault.")


def extract_original_credit(original_desc, target_user, ig_username):
    """
    Preserves the original creator credit from the source caption whenever present
    (e.g. Credit: @..., Video by @..., Source: @..., VC: @..., 📸 @...).
    Falls back to target_user if it is an external account.
    """
    if original_desc:
        credit_patterns = [
            r'(?:credit|source|video\s*by|video|vc|footage|courtesy(?:\s+of)?|captured\s*by|filmed\s*by|by)\s*[:\-]?\s*@([A-Za-z0-9_.]+)',
            r'(?:🎥|📸|📹|🎬)\s*[:\-]?\s*@([A-Za-z0-9_.]+)',
        ]
        found = []
        for pat in credit_patterns:
            for m in re.finditer(pat, original_desc, re.IGNORECASE):
                handle = m.group(1).strip(".")
                if handle.lower() != ig_username.lower() and handle not in found:
                    found.append(handle)
        if found:
            return " ".join(f"@{h}" for h in found[:2])

    if target_user and target_user.lower() != ig_username.lower():
        return f"@{target_user}"
    return None

def build_seo_caption(original_desc, target_user, ig_username):
    """
    Builds an SEO-optimized caption with natural ocean/marine keywords,
    preserved original creator credit, and strictly 3-4 targeted hashtags.
    """
    clean_lines = []
    if original_desc:
        for raw_line in original_desc.split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            low = line.lower()
            if line.startswith("#"):
                continue
            if any(low.startswith(p) for p in ("follow", "credit", "source", "vc:", "vc ", "video by", "via ", "dm for", "tag a")):
                continue
            line_no_tags = re.sub(r"#\w+", "", line).strip()
            if line_no_tags:
                clean_lines.append(line_no_tags)

    if clean_lines:
        body = " ".join(clean_lines[:2])
        if len(body) > 260:
            body = body[:257].rsplit(" ", 1)[0] + "..."
    else:
        body = "Exploring the hidden wonders of marine life beneath the waves."

    # Pick 3-4 targeted SEO hashtags based on content keywords
    text_low = (body + " " + (original_desc or "")).lower()
    if any(k in text_low for k in ("shark", "ray", "manta", "hammerhead")):
        hashtags = "#sharks #marinelife #oceanlife #underwater"
    elif any(k in text_low for k in ("whale", "orca", "dolphin", "humpback")):
        hashtags = "#whales #marinelife #oceanlife #ocean"
    elif any(k in text_low for k in ("octopus", "squid", "jellyfish", "deep sea", "deepsea", "abyss", "rov", "mbari", "schmidt")):
        hashtags = "#deepsea #marinelife #marinebiology #ocean"
    elif any(k in text_low for k in ("coral", "reef", "turtle", "fish", "diver", "scuba")):
        hashtags = "#coralreef #marinelife #underwater #ocean"
    else:
        hashtags = "#oceanlife #marinelife #deepsea #ocean"

    cta = f"Follow @{ig_username} for daily ocean wonders, deep-sea discoveries, and marine life facts."
    credit = extract_original_credit(original_desc, target_user, ig_username)
    if credit:
        return f"{body}\n\nCredit: {credit}\n{cta}\n\n{hashtags}"
    return f"{body}\n\n{cta}\n\n{hashtags}"

def curate_and_publish_reel():
    clean_old_files()
    tried_urls = set()
    max_attempts = 5
    
    for attempt in range(1, max_attempts + 1):
        selected_url, target_user = select_candidate_reel(exclude_urls=tried_urls)
        tried_urls.add(selected_url)
        print(f"\n[Attempt {attempt}/{max_attempts}] Active Target Reel: {selected_url} (Creator: @{target_user})")
        
        # Download with yt-dlp & extract original description
        Path("temp").mkdir(exist_ok=True)
        raw_video = Path("temp/download_raw.mp4")
        ready_video = Path("temp/reel_ready.mp4")
        
        if raw_video.exists(): raw_video.unlink()
        if ready_video.exists(): ready_video.unlink()
        
        try:
            print("[*] Fetching metadata with yt-dlp...")
            desc_cmd = ["yt-dlp", "--dump-json", selected_url]
            desc_res = subprocess.run(desc_cmd, capture_output=True, text=True)
            original_desc = ""
            if desc_res.returncode == 0:
                try:
                    meta = json.loads(desc_res.stdout)
                    original_desc = meta.get("description", "")
                except Exception:
                    pass

            print("[*] Downloading video with yt-dlp...")
            dl_cmd = ["yt-dlp", "-f", "mp4/best", "-o", str(raw_video), selected_url]
            subprocess.run(dl_cmd, check=True)
            
            # Audio & Video Normalization for Meta Graph API compliance
            print("[*] Processing video with FFmpeg (+faststart, H.264/AAC, 90s cap)...")
            ff_cmd = [
                "ffmpeg", "-y", "-i", str(raw_video),
                "-t", "90",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                "-af", "volume=0.85",
                "-movflags", "+faststart",
                str(ready_video)
            ]
            subprocess.run(ff_cmd, check=True)
            
            # Generate SEO-optimized caption with 3-4 targeted hashtags
            caption = build_seo_caption(original_desc, target_user, CONFIG["instagram_username"])
            
            # Direct Meta Resumable Binary Upload for Instagram
            ig_media_id = upload_and_publish_reel_resumable(str(ready_video), caption)
            
            # Direct Meta Facebook Page Reels Upload
            try:
                fb_media_id = publish_facebook_reel(str(ready_video), caption)
            except Exception as fb_err:
                print(f"[!] Facebook Page Reel notice: {fb_err}")
                
            record_posted_url(selected_url)
            print(f"[Done] Multi-platform publication finished! IG ID: {ig_media_id}")
            fb_status = f"Published (ID: {fb_media_id})" if 'fb_media_id' in locals() and fb_media_id else "Logged"
            alert_text = (
                "🎉 <b>New Ocean Wikipedia Reel Published!</b>\n\n"
                f"👤 <b>Creator Credit:</b> @{target_user}\n"
                f"📱 <b>Instagram Media ID:</b> <code>{ig_media_id}</code>\n"
                f"📘 <b>Facebook Page:</b> {fb_status}\n"
                f"🔗 <b>Source Reel:</b> {selected_url}\n\n"
                "🌊 <i>Live on Instagram & Facebook!</i>"
            )
            send_telegram_alert(alert_text)
            return ig_media_id
            
        except Exception as err:
            print(f"[!] Attempt {attempt} failed for {selected_url}: {err}")
            record_posted_url(selected_url)  # blacklist failed reel in history so it won't be repeated
            if attempt == max_attempts:
                raise err
            print("[*] Retrying with another fresh candidate from the vault...")

def pick_own_reel_for_story():
    """
    Picks one of @oceanwikipedia's own published reels via Graph API
    (falls back to oceanwikipedia vault if API returns none).
    """
    ig_id = get_verified_instagram_id()
    token = "".join(CONFIG["page_access_token"].split())
    try:
        res = requests.get(
            f"{BASE_URL}/{ig_id}/media",
            params={"fields": "id,media_type,media_product_type,permalink", "limit": 25, "access_token": token},
            timeout=15
        ).json()
        own_reels = [
            m["permalink"] for m in res.get("data", [])
            if m.get("permalink") and (m.get("media_type") == "VIDEO" or m.get("media_product_type") == "REELS")
        ]
        if own_reels:
            return random.choice(own_reels)
    except Exception as e:
        print(f"[!] Warning fetching own reels for story: {e}")

    vault = load_curated_vault()
    ow = vault.get("oceanwikipedia", [])
    if ow:
        return random.choice(ow)
    raise Exception("No @oceanwikipedia reel found for Story.")

def curate_and_publish_story():
    clean_old_files()
    Path("temp").mkdir(exist_ok=True)
    raw_video = Path("temp/story_raw.mp4")
    ready_video = Path("temp/story_ready.mp4")

    for attempt in range(1, 4):
        selected_url = pick_own_reel_for_story()
        print(f"\n[*] [Story Attempt {attempt}/3] Selected @oceanwikipedia reel: {selected_url}")
        if raw_video.exists(): raw_video.unlink()
        if ready_video.exists(): ready_video.unlink()

        try:
            subprocess.run(["yt-dlp", "-f", "mp4/best", "-o", str(raw_video), selected_url], check=True)
            # Instagram Video Stories support up to 60s
            subprocess.run([
                "ffmpeg", "-y", "-i", str(raw_video),
                "-t", "60",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                "-af", "volume=0.85",
                "-movflags", "+faststart",
                str(ready_video)
            ], check=True)

            story_id = publish_video_story_resumable(str(ready_video))
            alert_text = (
                "🌊 <b>New Ocean Wikipedia Video Story Published!</b>\n\n"
                f"📱 <b>Instagram Media ID:</b> <code>{story_id}</code>\n"
                f"🎬 <b>Source Reel:</b> {selected_url}\n"
                "🕒 <b>Type:</b> 24h Ocean Reel Story\n"
                "✨ <i>Live on Instagram!</i>"
            )
            send_telegram_alert(alert_text)
            return story_id
        except Exception as err:
            print(f"[!] Story attempt {attempt} failed for {selected_url}: {err}")
            if attempt == 3:
                raise err

if __name__ == "__main__":
    import sys
    action = sys.argv[1] if len(sys.argv) > 1 else "reel"
    if action == "story":
        curate_and_publish_story()
    else:
        curate_and_publish_reel()
