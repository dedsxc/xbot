import json
import os
import threading
import time

# Common
from internal.config import config
from common.logger import log

# Selenium 4
from selenium_stealth import stealth
from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, StaleElementReferenceException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service as ChromiumService
from selenium.webdriver.common.by import By
from selenium.webdriver.support.wait import WebDriverWait

_browser_lock = threading.Lock()

COMPOSE_URL = "https://x.com/compose/post"
COOKIE_URL = "https://x.com/robots.txt"
EDITOR_XPATHS = (
    "//div[@role='dialog']//div[contains(@class, 'public-DraftStyleDefault-block')]",
    "//div[contains(@class, 'public-DraftStyleDefault-block')]",
)
FILE_INPUT_XPATHS = (
    "//div[@role='dialog']//input[@data-testid='fileInput']",
    "//input[@data-testid='fileInput']",
)
POST_BUTTON_XPATHS = (
    "//div[@role='dialog']//button[@data-testid='tweetButton']",
    "//button[@data-testid='tweetButton']",
    "//button[@data-testid='tweetButtonInline']",
)

CHROME_ARGUMENTS = (
    "--incognito",
    "--headless",
    # Do not use --headless=new: it crashes Chromium 112 on Alpine 3.17.
    "--disable-dev-shm-usage",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-default-apps",
    "--disable-sync",
    "--disable-translate",
    "--metrics-recording-only",
    "--mute-audio",
    "--no-first-run",
    "--disable-software-rasterizer",
    # Keep Blink images enabled: disabling them breaks X's client-side image/blob decoding during media upload.
    "--renderer-process-limit=1",
    "--js-flags=--max-old-space-size=256",
)


def _build_chrome_options():
    options = Options()
    for argument in CHROME_ARGUMENTS:
        options.add_argument(argument)
    return options


def _safe_screenshot(driver, path):
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if driver.save_screenshot(path) is False:
            log.warning("[browser] Unable to save screenshot %s", path)
    except Exception as screenshot_err:
        log.warning("[browser] Unable to save screenshot %s: %s", path, screenshot_err)


def _find_first_element(driver, xpaths):
    for xpath in xpaths:
        try:
            return driver.find_element(By.XPATH, xpath)
        except NoSuchElementException:
            continue
    return None


def _find_enabled_post_button(driver):
    for xpath in POST_BUTTON_XPATHS:
        try:
            button = driver.find_element(By.XPATH, xpath)
        except NoSuchElementException:
            continue
        if button.get_attribute("aria-disabled") != "true":
            return button
    return False


def sanitize_cookie(cookie):
    cookie = dict(cookie)
    same_site = cookie.get("sameSite")
    if same_site not in ("Strict", "Lax", "None"):
        cookie["sameSite"] = "Lax"
    cookie.pop("hostOnly", None)
    cookie.pop("session", None)
    return cookie


def import_external_cookies(driver, cookie_file, url=None):
    target_url = COOKIE_URL if url is None else url

    if not cookie_file or not os.path.isfile(cookie_file):
        log.warning(
            "[import_external_cookies] Cookie file not configured or missing: %s",
            cookie_file,
        )
        return 0

    with open(cookie_file, "r", encoding="utf-8") as f:
        cookies = json.load(f)

    if not isinstance(cookies, list):
        log.error(
            "[import_external_cookies] Cookie file must contain a JSON list: %s",
            cookie_file,
        )
        raise ValueError("Cookie file must contain a JSON list")

    fixed_cookies = [sanitize_cookie(c) for c in cookies]
    driver.get(target_url)

    imported = 0
    for cookie in fixed_cookies:
        try:
            driver.add_cookie(cookie)
            imported += 1
        except Exception as e:
            log.warning(
                "[import_external_cookies] Failed to add cookie %s: %s",
                cookie.get("name"),
                e,
            )

    log.info("[import_external_cookies] Imported %s/%s cookies", imported, len(fixed_cookies))
    return imported


def tweet_with_media(filename=None, tweet_text=None, tweet_comment=None):
    with _browser_lock:
        driver = None
        try:
            options = _build_chrome_options()
            driver = webdriver.Chrome(
                service=ChromiumService("/usr/bin/chromedriver"), options=options
            )
            driver.set_window_size(800, 900)

            selenium_timeout = config.getint("global", "selenium_timeout", fallback=10)
            driver.set_page_load_timeout(max(30, selenium_timeout * 3))

            stealth(
                driver,
                languages=["en-US", "en"],
                vendor="Google Inc.",
                platform="Win32",
                webgl_vendor="Intel Inc.",
                renderer="Intel Iris OpenGL Engine",
                fix_hairline=True,
            )

            cookie_file = config.get("global", "cookie_file", fallback=None)
            import_external_cookies(driver, cookie_file)
            driver.get(COMPOSE_URL)

            twitter_post_media_selenium(driver, tweet_text, filename)
        except Exception as e:
            current_url = "unknown"
            if driver is not None:
                try:
                    current_url = driver.current_url
                except Exception:
                    current_url = "unknown"
                _safe_screenshot(driver, "screenshot/error.png")
            log.error(
                "[tweet_with_media] Error while posting tweet (%s at %s): %s",
                type(e).__name__,
                current_url,
                e,
            )
        finally:
            if driver is not None:
                try:
                    driver.quit()
                except Exception as quit_err:
                    log.warning("[tweet_with_media] Failed to quit driver: %s", quit_err)


def twitter_post_media_selenium(driver, status, filename=None):
    selenium_timeout = config.getint("global", "selenium_timeout", fallback=10)

    if status:
        # Wait for block to write comment
        editor = WebDriverWait(
            driver,
            selenium_timeout,
            ignored_exceptions=(NoSuchElementException, StaleElementReferenceException),
        ).until(lambda d: _find_first_element(d, EDITOR_XPATHS))
        editor.send_keys(status)

    if isinstance(filename, (list, tuple)):
        files = "\n".join(item for item in filename if item)
    elif filename:
        files = filename
    else:
        files = ""

    if files:
        file_input = WebDriverWait(
            driver,
            selenium_timeout,
            ignored_exceptions=(NoSuchElementException, StaleElementReferenceException),
        ).until(lambda d: _find_first_element(d, FILE_INPUT_XPATHS))
        file_input.send_keys(files)
        _safe_screenshot(driver, "screenshot/status_post.png")

    # Wait for media to be uploaded
    time.sleep(selenium_timeout)

    # Wait until the post button is present and enabled
    post_button = WebDriverWait(
        driver,
        selenium_timeout,
        ignored_exceptions=(NoSuchElementException, StaleElementReferenceException),
    ).until(_find_enabled_post_button)
    post_button.click()
    _safe_screenshot(driver, "screenshot/last_media_upload.png")

    # Wait for media to be uploaded
    time.sleep(selenium_timeout)
    log.info("[twitter_post_media_selenium] post media successfull")
