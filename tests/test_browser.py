"""Unit tests for internal.api.browser."""

import contextlib
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


def _module_available(name):
    try:
        __import__(name)
    except ImportError:
        return False
    return True


def _make_module(name, is_package=False, **attributes):
    module = types.ModuleType(name)
    if is_package:
        module.__path__ = []
    for attribute, value in attributes.items():
        setattr(module, attribute, value)
    sys.modules[name] = module
    return module


class _StubOptions:
    def __init__(self):
        self.arguments = []
        self.experimental_options = {}

    def add_argument(self, argument):
        self.arguments.append(argument)

    def add_experimental_option(self, name, value):
        self.experimental_options[name] = value


class _StubService:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs


class _StubBy:
    XPATH = "xpath"
    CSS_SELECTOR = "css selector"
    ID = "id"
    NAME = "name"


class _StubExpectedConditions:
    @staticmethod
    def presence_of_element_located(locator):
        def _presence(driver):
            return driver.find_element(*locator)

        return _presence

    @staticmethod
    def element_to_be_clickable(locator):
        def _clickable(driver):
            return driver.find_element(*locator)

        return _clickable


class _StubWebDriverWait:
    """Wait double that polls a condition and honours ignored exceptions."""

    max_attempts = 50

    def __init__(self, driver, timeout, poll_frequency=0.5, ignored_exceptions=None):
        self.driver = driver
        self.timeout = timeout
        self.poll_frequency = poll_frequency
        self.ignored_exceptions = ignored_exceptions or ()

    def until(self, condition):
        last_exception = None
        for attempt in range(self.max_attempts):
            try:
                result = condition(self.driver)
                if result:
                    return result
            except self.ignored_exceptions as exc:
                last_exception = exc
            if attempt + 1 < self.max_attempts:
                time.sleep(0)
        if last_exception is not None:
            raise last_exception
        raise TimeoutError("condition was not satisfied")


class _StubChrome:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs


class _StubNoSuchElementException(Exception):
    pass


class _StubStaleElementReferenceException(Exception):
    pass


def _install_selenium_stubs():
    selenium = _make_module("selenium", is_package=True)
    webdriver = _make_module("selenium.webdriver", is_package=True, Chrome=_StubChrome)
    chrome = _make_module("selenium.webdriver.chrome", is_package=True)
    options = _make_module("selenium.webdriver.chrome.options", Options=_StubOptions)
    service = _make_module("selenium.webdriver.chrome.service", Service=_StubService)
    common = _make_module("selenium.webdriver.common", is_package=True)
    by = _make_module("selenium.webdriver.common.by", By=_StubBy)
    support = _make_module("selenium.webdriver.support", is_package=True)
    expected_conditions = _make_module(
        "selenium.webdriver.support.expected_conditions",
        presence_of_element_located=_StubExpectedConditions.presence_of_element_located,
        element_to_be_clickable=_StubExpectedConditions.element_to_be_clickable,
    )
    wait = _make_module("selenium.webdriver.support.wait", WebDriverWait=_StubWebDriverWait)
    selenium_common = _make_module("selenium.common", is_package=True)
    exceptions = _make_module(
        "selenium.common.exceptions",
        NoSuchElementException=_StubNoSuchElementException,
        StaleElementReferenceException=_StubStaleElementReferenceException,
    )

    selenium.webdriver = webdriver
    selenium.common = selenium_common
    webdriver.chrome = chrome
    webdriver.common = common
    webdriver.support = support
    chrome.options = options
    chrome.service = service
    common.by = by
    support.expected_conditions = expected_conditions
    support.wait = wait
    selenium_common.exceptions = exceptions


def _install_stealth_stub():
    _make_module("selenium_stealth", stealth=lambda driver, **kwargs: None)


HAS_REAL_SELENIUM = _module_available("selenium")
if not HAS_REAL_SELENIUM:
    _install_selenium_stubs()
if not _module_available("selenium_stealth"):
    _install_stealth_stub()

import internal.api.browser as browser  # noqa: E402


class _FakeButton:
    def __init__(self, test_id, aria_disabled="false", aria_sequence=None):
        self.test_id = test_id
        self.aria_disabled = aria_disabled
        self.aria_sequence = list(aria_sequence) if aria_sequence is not None else None
        self.clicked = False
        self.get_attribute_calls = []

    def get_attribute(self, name):
        if name == "aria-disabled":
            self.get_attribute_calls.append(name)
            if self.aria_sequence is not None:
                if len(self.aria_sequence) > 1:
                    outcome = self.aria_sequence.pop(0)
                else:
                    outcome = self.aria_sequence[0]
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            return self.aria_disabled
        if name == "data-testid":
            return self.test_id
        return None

    def click(self):
        self.clicked = True


class _FakeInput:
    def __init__(self):
        self.sent_keys = []

    def send_keys(self, value):
        self.sent_keys.append(value)


class _FakeComposeDriver:
    """DOM-like fake supporting both background and modal composers."""

    def __init__(
        self,
        with_background=True,
        with_modal=False,
        background_button_disabled="false",
        modal_button_disabled="false",
        background_button_sequence=None,
        modal_button_sequence=None,
    ):
        self.elements = {}
        if with_background:
            self.elements[("background", "editor")] = _FakeInput()
            self.elements[("background", "file")] = _FakeInput()
            self.elements[("background", "tweetButtonInline")] = _FakeButton(
                "tweetButtonInline",
                aria_disabled=background_button_disabled,
                aria_sequence=background_button_sequence,
            )
        if with_modal:
            self.elements[("modal", "editor")] = _FakeInput()
            self.elements[("modal", "file")] = _FakeInput()
            self.elements[("modal", "tweetButton")] = _FakeButton(
                "tweetButton",
                aria_disabled=modal_button_disabled,
                aria_sequence=modal_button_sequence,
            )
        self.find_calls = []
        self.screenshots = []

    def element(self, scope, kind):
        return self.elements[(scope, kind)]

    def find_element(self, by, value):
        self.find_calls.append((by, value))
        if by != browser.By.XPATH:
            raise browser.NoSuchElementException("only xpath is supported")

        if "public-DraftStyleDefault-block" in value:
            kind = "editor"
        elif "fileInput" in value:
            kind = "file"
        elif "tweetButtonInline" in value:
            kind = "tweetButtonInline"
        elif "tweetButton" in value:
            kind = "tweetButton"
        else:
            raise browser.NoSuchElementException("unknown selector: %s" % value)

        scope = "modal" if "role='dialog'" in value else "background"
        try:
            return self.elements[(scope, kind)]
        except KeyError:
            raise browser.NoSuchElementException(
                "no %s element in %s composer" % (kind, scope)
            )

    def save_screenshot(self, path):
        self.screenshots.append(path)
        return True


class BrowserTestCase(unittest.TestCase):
    def _patch_browser_session(self):
        stack = contextlib.ExitStack()
        driver = mock.MagicMock()
        stack.enter_context(mock.patch.object(browser.webdriver, "Chrome", return_value=driver))
        stack.enter_context(mock.patch.object(browser, "ChromiumService"))
        stack.enter_context(mock.patch.object(browser, "stealth"))
        stack.enter_context(mock.patch.object(browser.os, "makedirs"))
        import_mock = stack.enter_context(mock.patch.object(browser, "import_external_cookies"))
        post_mock = stack.enter_context(mock.patch.object(browser, "twitter_post_media_selenium"))
        return stack, driver, import_mock, post_mock

    def _assert_browser_lock_released(self):
        acquired = browser._browser_lock.acquire(blocking=False)
        self.assertTrue(acquired, "_browser_lock was left locked")
        if acquired:
            browser._browser_lock.release()

    def _run_post(self, driver, status, filename=None):
        with mock.patch.object(
            browser, "WebDriverWait", _StubWebDriverWait
        ), mock.patch.object(browser.time, "sleep"), mock.patch.object(
            browser.os, "makedirs"
        ):
            browser.twitter_post_media_selenium(driver, status, filename)

    def _write_cookie_file(self, cookies):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        try:
            json.dump(cookies, handle)
            return handle.name
        finally:
            handle.close()

    def _run_with_failure(self, **side_effects):
        stack, driver, import_mock, post_mock = self._patch_browser_session()
        with stack:
            if "import_cookies" in side_effects:
                import_mock.side_effect = side_effects["import_cookies"]
            if "driver_get" in side_effects:
                driver.get.side_effect = side_effects["driver_get"]
            if "post" in side_effects:
                post_mock.side_effect = side_effects["post"]
            if "screenshot" in side_effects:
                driver.save_screenshot.side_effect = side_effects["screenshot"]
            if "quit" in side_effects:
                driver.quit.side_effect = side_effects["quit"]
            with mock.patch.object(browser.log, "error") as log_error, mock.patch.object(
                browser.log, "warning"
            ) as log_warning:
                browser.tweet_with_media(tweet_text="hello")

        driver.quit.assert_called_once()
        self._assert_browser_lock_released()
        return driver, log_error, log_warning

    def test_lock_serializes_concurrent_browser_sessions(self):
        stack, driver, _, _ = self._patch_browser_session()
        with stack:
            active = 0
            max_active = 0
            counter_lock = threading.Lock()

            def fake_stealth(driver, **kwargs):
                nonlocal active, max_active
                with counter_lock:
                    active += 1
                    max_active = max(max_active, active)
                time.sleep(0.05)
                with counter_lock:
                    active -= 1

            browser.stealth.side_effect = fake_stealth
            barrier = threading.Barrier(4)
            errors = []

            def worker(index):
                try:
                    barrier.wait()
                    browser.tweet_with_media(tweet_text=str(index))
                except Exception as exc:  # pragma: no cover - asserted below
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(index,)) for index in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(errors, [])
        self.assertEqual(max_active, 1)
        self.assertEqual(driver.quit.call_count, 4)
        self._assert_browser_lock_released()

    def test_driver_quit_when_cookie_import_fails(self):
        _, log_error, _ = self._run_with_failure(import_cookies=RuntimeError("cookie failure"))
        args = log_error.call_args.args
        self.assertEqual(args[1], "RuntimeError")
        self.assertIn("cookie failure", str(args[-1]))

    def test_driver_quit_when_navigation_fails(self):
        _, log_error, _ = self._run_with_failure(driver_get=RuntimeError("navigation failure"))
        args = log_error.call_args.args
        self.assertEqual(args[1], "RuntimeError")
        self.assertIn("navigation failure", str(args[-1]))

    def test_driver_quit_when_posting_fails(self):
        stack, driver, _, post_mock = self._patch_browser_session()
        with stack:
            driver.current_url = "https://x.com/compose/post"
            post_mock.side_effect = RuntimeError("post failure")
            with mock.patch.object(browser.log, "error") as log_error:
                browser.tweet_with_media(tweet_text="hello")
        driver.quit.assert_called_once()
        self._assert_browser_lock_released()
        args = log_error.call_args.args
        self.assertEqual(args[1], "RuntimeError")
        self.assertEqual(args[2], "https://x.com/compose/post")
        self.assertIn("post failure", str(args[-1]))

    def test_driver_quit_when_error_screenshot_fails(self):
        stack, driver, _, post_mock = self._patch_browser_session()
        with stack:
            driver.current_url = "https://x.com/compose/post"
            post_mock.side_effect = RuntimeError("post failure")
            driver.save_screenshot.side_effect = RuntimeError("screenshot failure")
            with mock.patch.object(browser.log, "error") as log_error, mock.patch.object(
                browser.log, "warning"
            ) as log_warning:
                browser.tweet_with_media(tweet_text="hello")
        driver.quit.assert_called_once()
        self._assert_browser_lock_released()
        args = log_error.call_args.args
        self.assertEqual(args[1], "RuntimeError")
        self.assertEqual(args[2], "https://x.com/compose/post")
        self.assertIn("post failure", str(args[-1]))
        warning_messages = [str(call.args[0]).lower() for call in log_warning.call_args_list]
        self.assertTrue(any("screenshot" in message for message in warning_messages))

    def test_current_url_failure_logs_cleanly_and_still_cleans_up(self):
        stack, driver, _, post_mock = self._patch_browser_session()
        with stack:
            type(driver).current_url = mock.PropertyMock(
                side_effect=RuntimeError("url failure")
            )
            post_mock.side_effect = RuntimeError("post failure")
            with mock.patch.object(browser.log, "error") as log_error:
                browser.tweet_with_media(tweet_text="hello")

        driver.save_screenshot.assert_called()
        driver.quit.assert_called_once()
        self._assert_browser_lock_released()
        args = log_error.call_args.args
        self.assertEqual(args[1], "RuntimeError")
        self.assertEqual(args[2], "unknown")
        self.assertIn("post failure", str(args[-1]))

    def test_quit_failure_does_not_escape_or_keep_lock(self):
        stack, driver, _, _ = self._patch_browser_session()
        with stack:
            driver.quit.side_effect = RuntimeError("quit failure")
            with mock.patch.object(browser.log, "warning") as log_warning:
                browser.tweet_with_media(tweet_text="hello")

        driver.quit.assert_called_once()
        log_warning.assert_called()
        self._assert_browser_lock_released()

    def test_chrome_startup_failure_skips_cleanup_and_releases_lock(self):
        with mock.patch.object(
            browser.webdriver, "Chrome", side_effect=RuntimeError("startup failure")
        ), mock.patch.object(browser, "ChromiumService"), mock.patch.object(
            browser, "_safe_screenshot"
        ) as screenshot_mock, mock.patch.object(
            browser.log, "error"
        ) as log_error:
            browser.tweet_with_media(tweet_text="hello")

        log_error.assert_called_once()
        args = log_error.call_args.args
        self.assertEqual(args[1], "RuntimeError")
        self.assertEqual(args[2], "unknown")
        self.assertIn("startup failure", str(args[-1]))
        screenshot_mock.assert_not_called()
        self._assert_browser_lock_released()

    def test_lightweight_chrome_options(self):
        options = browser._build_chrome_options()

        if HAS_REAL_SELENIUM:
            from selenium.webdriver.chrome.options import Options as RealOptions

            self.assertIsInstance(options, RealOptions)

        required_arguments = (
            "--incognito",
            "--headless",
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
            "--renderer-process-limit=1",
            "--js-flags=--max-old-space-size=256",
        )
        for argument in required_arguments:
            self.assertIn(argument, options.arguments)
        self.assertIn("--headless", options.arguments)
        self.assertNotIn("--headless=new", options.arguments)
        self.assertNotIn("--blink-settings=imagesEnabled=false", options.arguments)
        self.assertNotIn("prefs", options.experimental_options)

    def test_window_size_and_page_load_timeout(self):
        for configured_timeout, expected_timeout in ((5, 30), (20, 60)):
            with self.subTest(configured_timeout=configured_timeout):
                stack, driver, _, _ = self._patch_browser_session()
                with stack, mock.patch.object(
                    browser.config, "getint", return_value=configured_timeout
                ):
                    browser.tweet_with_media(tweet_text="hello")

                driver.set_window_size.assert_called_once_with(800, 900)
                driver.set_page_load_timeout.assert_called_once_with(expected_timeout)

    def test_import_cookies_sanitizes_and_skips_refresh(self):
        driver = mock.MagicMock()
        cookies = [
            {
                "name": "auth",
                "value": "token",
                "sameSite": "invalid",
                "hostOnly": True,
                "session": True,
            },
            {"name": "other", "value": "value", "sameSite": "None"},
        ]
        cookie_path = self._write_cookie_file(cookies)

        try:
            with mock.patch.object(browser.time, "sleep") as sleep_mock, mock.patch(
                "builtins.print"
            ) as print_mock, mock.patch.object(browser.log, "info") as info_mock:
                imported = browser.import_external_cookies(driver, cookie_path)
        finally:
            os.unlink(cookie_path)

        self.assertEqual(imported, 2)
        driver.get.assert_called_once_with("https://x.com/robots.txt")
        driver.refresh.assert_not_called()
        sleep_mock.assert_not_called()
        print_mock.assert_not_called()
        info_mock.assert_called()
        self.assertEqual(driver.add_cookie.call_count, 2)

        first_cookie = driver.add_cookie.call_args_list[0].args[0]
        self.assertEqual(first_cookie["sameSite"], "Lax")
        self.assertNotIn("hostOnly", first_cookie)
        self.assertNotIn("session", first_cookie)
        self.assertEqual(cookies[0]["sameSite"], "invalid")

    def test_import_cookies_missing_file_warns_without_navigation(self):
        for cookie_file in (None, "/does/not/exist/cookies.json"):
            with self.subTest(cookie_file=cookie_file):
                driver = mock.MagicMock()
                with mock.patch.object(browser.log, "warning") as warning_mock:
                    imported = browser.import_external_cookies(driver, cookie_file)

                self.assertEqual(imported, 0)
                driver.get.assert_not_called()
                warning_mock.assert_called()

    def test_import_cookies_parses_before_navigation(self):
        driver = mock.MagicMock()
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        try:
            handle.write("{not valid json")
            handle.close()
            cookie_path = handle.name
            with self.assertRaises(json.JSONDecodeError):
                browser.import_external_cookies(driver, cookie_path)
        finally:
            os.unlink(handle.name)

        driver.get.assert_not_called()

    def test_import_cookies_partial_failure_returns_success_count(self):
        driver = mock.MagicMock()
        driver.add_cookie.side_effect = [RuntimeError("bad cookie"), None]
        cookies = [
            {"name": "broken", "value": "one"},
            {"name": "working", "value": "two"},
        ]
        cookie_path = self._write_cookie_file(cookies)

        try:
            with mock.patch.object(browser.log, "warning") as warning_mock:
                imported = browser.import_external_cookies(driver, cookie_path)
        finally:
            os.unlink(cookie_path)

        self.assertEqual(imported, 1)
        self.assertEqual(driver.add_cookie.call_count, 2)
        warning_mock.assert_called()
        self.assertIn("broken", str(warning_mock.call_args.args[1]))

    def test_import_cookies_non_list_raises_before_navigation(self):
        driver = mock.MagicMock()
        cookie_path = self._write_cookie_file({"name": "not-a-list"})

        try:
            with mock.patch.object(browser.log, "error") as error_mock:
                with self.assertRaises(ValueError):
                    browser.import_external_cookies(driver, cookie_path)
        finally:
            os.unlink(cookie_path)

        driver.get.assert_not_called()
        error_mock.assert_called()

    def test_import_cookies_uses_default_and_explicit_urls(self):
        cookie_path = self._write_cookie_file([{"name": "auth", "value": "token"}])
        default_driver = mock.MagicMock()
        explicit_driver = mock.MagicMock()

        try:
            with mock.patch.object(
                browser, "COOKIE_URL", "https://patched.example/cookies"
            ):
                browser.import_external_cookies(default_driver, cookie_path)
            browser.import_external_cookies(
                explicit_driver, cookie_path, "https://explicit.example/cookies"
            )
        finally:
            os.unlink(cookie_path)

        default_driver.get.assert_called_once_with("https://patched.example/cookies")
        explicit_driver.get.assert_called_once_with("https://explicit.example/cookies")

    def test_tweet_loads_robots_then_compose_once(self):
        driver = mock.MagicMock()
        cookies = [{"name": "auth", "value": "token", "sameSite": "Lax"}]
        cookie_path = self._write_cookie_file(cookies)

        original_get = browser.config.get

        def fake_get(section, option, *args, **kwargs):
            if section == "global" and option == "cookie_file":
                return cookie_path
            return original_get(section, option, *args, **kwargs)

        try:
            with mock.patch.object(
                browser.webdriver, "Chrome", return_value=driver
            ), mock.patch.object(browser, "ChromiumService"), mock.patch.object(
                browser, "stealth"
            ), mock.patch.object(
                browser, "twitter_post_media_selenium"
            ) as post_mock, mock.patch.object(
                browser.config, "get", side_effect=fake_get
            ), mock.patch.object(
                browser.time, "sleep"
            ) as sleep_mock:
                browser.tweet_with_media(tweet_text="hello")
        finally:
            os.unlink(cookie_path)

        self.assertEqual(
            driver.get.call_args_list,
            [mock.call("https://x.com/robots.txt"), mock.call("https://x.com/compose/post")],
        )
        self.assertNotIn(mock.call("https://x.com"), driver.get.call_args_list)
        driver.refresh.assert_not_called()
        sleep_mock.assert_not_called()
        driver.add_cookie.assert_called_once()
        post_mock.assert_called_once()
        driver.quit.assert_called_once()

    def test_safe_screenshot_creates_parent_and_warns_when_false(self):
        driver = mock.MagicMock()
        driver.save_screenshot.return_value = False

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "nested", "screenshot.png")
            with mock.patch.object(browser.log, "warning") as warning_mock:
                browser._safe_screenshot(driver, path)

            self.assertTrue(os.path.isdir(os.path.dirname(path)))

        driver.save_screenshot.assert_called_once_with(path)
        warning_mock.assert_called()

    def test_safe_screenshot_does_not_warn_when_true(self):
        driver = mock.MagicMock()
        driver.save_screenshot.return_value = True

        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "screenshot.png")
            with mock.patch.object(browser.log, "warning") as warning_mock:
                browser._safe_screenshot(driver, path)

        driver.save_screenshot.assert_called_once_with(path)
        warning_mock.assert_not_called()

    def test_modal_composer_is_preferred_over_background_inline(self):
        driver = _FakeComposeDriver(
            with_background=True,
            with_modal=True,
            background_button_disabled="true",
            modal_button_disabled="false",
        )

        self._run_post(driver, "hello", "photo.jpg")

        modal_editor = driver.element("modal", "editor")
        modal_file = driver.element("modal", "file")
        modal_button = driver.element("modal", "tweetButton")
        background_editor = driver.element("background", "editor")
        background_file = driver.element("background", "file")
        background_button = driver.element("background", "tweetButtonInline")

        self.assertEqual(modal_editor.sent_keys, ["hello"])
        self.assertEqual(modal_file.sent_keys, ["photo.jpg"])
        self.assertTrue(modal_button.clicked)
        self.assertEqual(background_editor.sent_keys, [])
        self.assertEqual(background_file.sent_keys, [])
        self.assertFalse(background_button.clicked)

        find_values = [value for _, value in driver.find_calls]
        self.assertIn(browser.EDITOR_XPATHS[0], find_values)
        self.assertIn(browser.FILE_INPUT_XPATHS[0], find_values)
        self.assertIn(browser.POST_BUTTON_XPATHS[0], find_values)

    def test_falls_back_to_inline_composer_without_dialog(self):
        driver = _FakeComposeDriver(
            with_background=True,
            with_modal=False,
            background_button_disabled="false",
        )

        self._run_post(driver, "hello", "photo.jpg")

        inline_editor = driver.element("background", "editor")
        inline_file = driver.element("background", "file")
        inline_button = driver.element("background", "tweetButtonInline")

        self.assertEqual(inline_editor.sent_keys, ["hello"])
        self.assertEqual(inline_file.sent_keys, ["photo.jpg"])
        self.assertTrue(inline_button.clicked)
        self.assertEqual(inline_button.test_id, "tweetButtonInline")

    def test_single_file_string_media_upload(self):
        driver = _FakeComposeDriver(with_background=True, with_modal=False)

        self._run_post(driver, "hello", "photo.jpg")

        self.assertEqual(
            driver.element("background", "file").sent_keys, ["photo.jpg"]
        )
        self.assertIn("screenshot/status_post.png", driver.screenshots)

    def test_multi_file_list_media_upload_joins_and_filters_falsy(self):
        driver = _FakeComposeDriver(with_background=True, with_modal=False)

        self._run_post(driver, "hello", ["a.jpg", "", None, "b.jpg"])

        self.assertEqual(
            driver.element("background", "file").sent_keys, ["a.jpg\nb.jpg"]
        )

    def test_multi_file_tuple_media_upload_joins_and_filters_falsy(self):
        driver = _FakeComposeDriver(with_background=True, with_modal=False)

        self._run_post(driver, "hello", ("a.jpg", "", None, "b.jpg"))

        self.assertEqual(
            driver.element("background", "file").sent_keys, ["a.jpg\nb.jpg"]
        )

    def test_status_none_does_not_send_editor_keys(self):
        driver = _FakeComposeDriver(with_background=True, with_modal=False)

        self._run_post(driver, None, "photo.jpg")

        self.assertEqual(driver.element("background", "editor").sent_keys, [])
        self.assertEqual(
            driver.element("background", "file").sent_keys, ["photo.jpg"]
        )

    def test_empty_filename_list_skips_upload_and_status_screenshot(self):
        driver = _FakeComposeDriver(with_background=True, with_modal=False)

        self._run_post(driver, "hello", [])

        self.assertEqual(driver.element("background", "file").sent_keys, [])
        self.assertNotIn("screenshot/status_post.png", driver.screenshots)
        self.assertIn("screenshot/last_media_upload.png", driver.screenshots)

    def test_status_none_and_empty_filename_are_safe(self):
        driver = _FakeComposeDriver(with_background=True, with_modal=False)

        self._run_post(driver, None, [])

        self.assertEqual(driver.element("background", "editor").sent_keys, [])
        self.assertEqual(driver.element("background", "file").sent_keys, [])
        self.assertNotIn("screenshot/status_post.png", driver.screenshots)

    def test_post_button_retries_until_enabled(self):
        cases = {
            "disabled_then_enabled": ["true", "false"],
            "stale_then_enabled": [
                browser.StaleElementReferenceException("stale button"),
                "false",
            ],
            "stale_and_disabled_then_enabled": [
                browser.StaleElementReferenceException("stale button"),
                "true",
                "false",
            ],
        }

        for label, sequence in cases.items():
            with self.subTest(case=label):
                driver = _FakeComposeDriver(
                    with_background=True,
                    with_modal=False,
                    background_button_sequence=list(sequence),
                )

                self._run_post(driver, None)

                button = driver.element("background", "tweetButtonInline")
                self.assertTrue(button.clicked)
                self.assertGreaterEqual(len(button.get_attribute_calls), len(sequence))


if __name__ == "__main__":
    unittest.main()
