import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import tomllib
import uuid
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tauri_webdriver import CONFIRM_KEY, INPUT_SETTLE_SECONDS, POLL_SECONDS, Window, visible_windows, wait_until, window_name, xdotool

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GUI_BINARY = REPOSITORY_ROOT / "gui/src-tauri/target/release/imfwizard-gui"
DEFAULT_CLI_BINARY = REPOSITORY_ROOT / "rust/target/release/imfwizard"
WINDOW_TITLE = "IMF Wizard"

# the heading has no click handler, a click there only focuses the webview
NEUTRAL_TARGET = ".toolbar-left h1"

PAGE_TIMEOUT_SECONDS = 60
IMPORT_TIMEOUT_SECONDS = 60
HINTS_TIMEOUT_SECONDS = 180
BUILD_TIMEOUT_SECONDS = 300
PREVIEW_TIMEOUT_SECONDS = 60
STATUS_TIMEOUT_SECONDS = 60
RESTART_TIMEOUT_SECONDS = 60
REVEAL_TIMEOUT_SECONDS = 60
OPEN_TIMEOUT_SECONDS = 60
PLAYHEAD_TIMEOUT_SECONDS = 60
CREATE_TIMEOUT_SECONDS = 900
# a click or a key press is answered in the page, not over the network
REACTION_TIMEOUT_SECONDS = 15

BUILD_TITLE = "Wizard End To End"

PROJECT_WIZARD = "imfwizard"
PROJECT_FILE_VERSION = 3

# both printed by imfwizard create --check on the media write_media makes
LANGUAGE_HINT = "The sound has no language set. Set one unless it has no spoken parts."
AUDIO_LEVEL_HINT_PREFIX = "The audio level is very high"

FINISHED_STAGES = ("Done", "Cancelled", "Failed", "Error")
DONE_STAGE = "Done"
ENCODE_STAGE = "Encode"
BUILD_NOTIFICATION_TITLE = "Build Complete"

SHORTCUTS_STORAGE_KEY = "imfwizard-shortcuts"
TIMELINE_ACTION = "view-timeline"
TIMELINE_LABEL = "Timeline"
TIMELINE_DEFAULT_CHORD = "Ctrl+2"
REBOUND_CHORD = "Ctrl+9"
CAPTURE_PROMPT = "press new shortcut"
SHORTCUT_TRIGGER_ID = "test-shortcut-trigger"

GPU_UNAVAILABLE_PREFIX = "GPU encoding unavailable"
UNAVAILABLE_VERSION = "unavailable"

FIXTURE_SIZE = "1920x1080"
FIXTURE_FPS = 24
BUILD_MEDIA_SECONDS = 1
PLAYBACK_MEDIA_SECONDS = 4
# the sine peaks at -18 dBTP, the level hint wants more than -3
SOUND_GAIN_DB = 17

PLAYBACK_TITLE = "Playback End To End"
TEXT_DIALOG = ".text-dialog"
PREVIEW_DEFAULT_TITLE = "Preview"
PLAYBACK_STALL_SECONDS = 10
# the tick to seek to, as how far along the ruler it has to sit at least
SEEK_TICK_LEFT_PERCENT = 20
SEEK_TICK_ID = "test-seek-tick"

XDG_DIRECTORIES = {
    "XDG_CONFIG_HOME": "config",
    "XDG_DATA_HOME": "data",
    "XDG_CACHE_HOME": "cache",
}

# the OS notification is outside the app, so the constructor is recorded
RECORD_NOTIFICATIONS = """
window.__testNotifications = [];
window.Notification = function (title, options) {
  window.__testNotifications.push({ title, options });
};
window.Notification.permission = "granted";
window.Notification.requestPermission = () => Promise.resolve("granted");
return typeof window.Notification;
"""

# reveal goes over D-Bus and no file manager runs here, the refusal is the trace
RECORD_REJECTIONS = """
window.__testRejections = [];
window.addEventListener("unhandledrejection", (event) => {
  window.__testRejections.push(String(event.reason));
});
return true;
"""

COMPONENT_VERSIONS = """
return [...document.querySelectorAll("#component-versions .component-version")].map(
  (row) => [row.querySelector("span").textContent, row.querySelector("output").textContent],
);
"""

PROGRESS_STATE = """
return {
  value: document.getElementById("progress-bar").value,
  stage: document.getElementById("progress-stage").textContent,
  stats: document.getElementById("progress-stats").textContent,
  visible: document.getElementById("progress-section").style.display !== "none",
};
"""

# css cannot pick a row out by its label, so the row's button is given an id
MARK_SHORTCUT_TRIGGER = """
const row = [...document.querySelectorAll(".shortcuts-row")].find(
  (candidate) => candidate.querySelector(".shortcuts-label").textContent === arguments[0],
);
if (!row) return null;
const trigger = row.querySelector(".shortcuts-binding");
trigger.id = arguments[1];
return trigger.textContent;
"""

JOBS_ROWS = """
return [...document.querySelectorAll("#jobs-tbody tr")].map((row) => {
  const cells = [...row.querySelectorAll("td")].map((cell) => cell.textContent);
  return { id: cells[0], source: cells[1], title: cells[2], state: cells[3] };
});
"""

RECENT_PATHS = """
return [...document.querySelectorAll("#recent-list .recent-item")].map(
  (item) => item.dataset.path,
);
"""

SEGMENTS = """
return [...document.querySelectorAll(arguments[0] + " .timeline-segment")].map(
  (segment) => ({
    index: segment.dataset.segIndex,
    duration: segment.querySelector(".segment-duration").textContent,
    active: segment.classList.contains("active"),
  }),
);
"""

PLAYHEAD_LEFT = """
const playhead = document.getElementById("ruler-playhead");
return playhead ? parseFloat(playhead.style.left) : null;
"""


def wait_while_playing(describe, check, session):
    began = time.monotonic()
    last_moved = began
    playhead = None
    dropped = None
    while True:
        try:
            result = check()
            position = session.execute(PLAYHEAD_LEFT)
        except OSError as connection_error:
            # the driver drops a connection now and then, and a poll can retry
            result, position, dropped = None, playhead, connection_error
        if result:
            return result
        now = time.monotonic()
        if position != playhead:
            playhead, last_moved = position, now
        if now - last_moved >= PLAYBACK_STALL_SECONDS:
            reason = f", last: {dropped}" if dropped else ""
            raise AssertionError(
                f"{describe}: the playhead stopped at {playhead}% for "
                f"{PLAYBACK_STALL_SECONDS}s, {now - began:.1f}s after the wait began"
                f"{reason}"
            )
        time.sleep(POLL_SECONDS)

# css cannot pick a tick out by where it sits, so the one to click is given an id
MARK_TICK = """
const ticks = [...document.querySelectorAll("#timeline-ruler .ruler-tick")];
const wanted = ticks.find((tick) => parseFloat(tick.style.left) >= arguments[0]);
if (!wanted) return null;
wanted.id = arguments[1];
return wanted.style.left;
"""


def gui_binary():
    binary = Path(os.environ.get("IMFWIZARD_GUI", DEFAULT_GUI_BINARY))
    assert binary.is_file(), f"GUI binary not found at {binary}"
    return binary


def cli_binary():
    binary = Path(os.environ.get("IMFWIZARD_CLI", DEFAULT_CLI_BINARY))
    assert binary.is_file(), f"CLI binary not found at {binary}"
    return binary


def application_environment(root):
    environment = dict(os.environ)
    # the app runs under XWayland on a wayland desktop, and under Xvfb in CI
    environment["GDK_BACKEND"] = "x11"
    for name, directory in XDG_DIRECTORIES.items():
        (root / directory).mkdir(parents=True, exist_ok=True)
        environment[name] = str(root / directory)
    # no session bus, so Reveal cannot reach the desktop's own file manager
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    environment.pop("DBUS_SESSION_BUS_ADDRESS", None)
    environment["XDG_RUNTIME_DIR"] = str(runtime)
    # gsettings writes through dconf over the session bus, and logs a warning per write without one
    environment["GSETTINGS_BACKEND"] = "memory"
    environment["IMFWIZARD_GUI_JOBS_FILE"] = str(root / "gui-jobs.jsonl")
    return environment


def open_window(environment, log_path):
    assert os.environ.get("DISPLAY"), "no DISPLAY: run under xvfb-run or a desktop"
    window = Window(gui_binary(), environment, log_path, WINDOW_TITLE)
    try:
        wait_until(
            "the page never loaded",
            lambda: window.session.find("#theme-toggle"),
            PAGE_TIMEOUT_SECONDS,
        )
        window.take_focus(NEUTRAL_TARGET)
    except Exception:
        window.close()
        raise
    return window


# the picture and sound the CLI's own conformance test makes
def write_media(directory, seconds):
    picture = directory / "source.mov"
    sound = directory / "sound.wav"
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"testsrc2=size={FIXTURE_SIZE}:rate={FIXTURE_FPS}:duration={seconds}",
        "-f", "lavfi",
        "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}",
        "-frames:v", str(FIXTURE_FPS * seconds),
        "-c:v", "ffv1", "-c:a", "pcm_s24le", "-shortest",
        str(picture),
    )
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"sine=frequency=1000:sample_rate=48000:duration={seconds}",
        "-af", f"volume={SOUND_GAIN_DB}dB",
        "-c:a", "pcm_s24le",
        str(sound),
    )
    return picture, sound


# Recent offers Retitle only for a project file with its package beside it
def write_project_beside(package_directory, title):
    project_path = project_path_beside(package_directory)
    project = {
        "wizard": PROJECT_WIZARD,
        "version": PROJECT_FILE_VERSION,
        "saved": datetime.now(timezone.utc).isoformat(),
        "form": {"title": title},
    }
    project_path.write_text(json.dumps(project))
    return project_path


def project_path_beside(package_directory):
    return package_directory.with_name(f"{package_directory.name}.{PROJECT_WIZARD}")


def run_ffmpeg(*arguments):
    made = subprocess.run(
        ("ffmpeg", "-y", "-v", "error", *arguments), capture_output=True, text=True
    )
    assert made.returncode == 0, made.stderr


def active_view(session):
    return session.execute("return document.querySelector('.view.active')?.id")


def wait_for_view(session, view):
    wait_until(
        f"{view} never became the active view",
        lambda: active_view(session) == view,
        REACTION_TIMEOUT_SECONDS,
    )


def overlay_hidden(session):
    return session.execute("return document.querySelector('.shortcuts-overlay').hidden")


def wait_for_overlay(session, hidden):
    wait_until(
        f"the shortcut list never became {'hidden' if hidden else 'visible'}",
        lambda: overlay_hidden(session) is hidden,
        REACTION_TIMEOUT_SECONDS,
    )


def body_classes(session):
    return session.property("body", "className").split()


# the footer is clipped in a small window, so the rendered text reads empty
def status_text(session):
    return session.property("#status-text", "textContent")


TIMELINE_CLIP_NAMES = """
return [...document.querySelectorAll("#timeline-editor .timeline-editor-clip")].map((clip) => clip.textContent);
"""
TIMELINE_SOUND_LABEL = '#timeline-editor [data-track="sound"] .timeline-editor-span-label'


def sound_track_label(session):
    return session.execute(
        "return document.querySelector(arguments[0])?.textContent ?? null", TIMELINE_SOUND_LABEL
    )


# the real GTK file picker, driven through its location bar
ASSET_ID_NAMED = """
const items = [...document.querySelectorAll("#asset-list .asset-item")];
return items.find((item) => item.querySelector(".asset-name").textContent === arguments[0])?.dataset.assetId ?? null;
"""


# Preview plays the picked asset, the built package or nothing
def pick_asset(window, name):
    asset_id = wait_until(
        f"{name} never reached the asset list",
        lambda: window.session.execute(ASSET_ID_NAMED, name),
        REACTION_TIMEOUT_SECONDS,
    )
    window.click(f'#asset-list .asset-item[data-asset-id="{asset_id}"]')


def choose_in_dialog(window, button, path):
    windows_before = visible_windows()
    window.click(button)
    window.answer_file_dialog(path, windows_before)


def hint_texts(session):
    wait_until(
        "the hints dialog never opened",
        lambda: session.property("#hints-dialog", "hidden") is False,
        HINTS_TIMEOUT_SECONDS,
    )
    return session.execute(
        "return [...document.querySelectorAll('#hints-list li')].map(item => item.textContent)"
    )


def stored_jobs(jobs_file):
    records = {}
    for line in jobs_file.read_text().splitlines():
        record = json.loads(line)
        records[record["config"]["id"]] = record
    return list(records.values())


@pytest.fixture
def window(tmp_path):
    opened = open_window(application_environment(tmp_path), tmp_path / "driver.log")
    yield opened
    # pytest shows this only when the test failed
    print(f"status: {status_text(opened.session)!r}")
    print(opened.output())
    opened.close()


def test_the_theme_toggle_switches_the_body_class_and_the_button(window):
    session = window.session
    assert session.text("#theme-toggle") == "🌙"

    window.click("#theme-toggle")
    wait_until(
        "the light theme never came on",
        lambda: "light" in body_classes(session),
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.text("#theme-toggle") == "☀️"

    window.click("#theme-toggle")
    wait_until(
        "the dark theme never came back",
        lambda: "light" not in body_classes(session),
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.text("#theme-toggle") == "🌙"


def test_the_shortcuts_switch_views_open_the_list_and_rebind(window):
    session = window.session

    window.press("ctrl+2")
    wait_for_view(session, "view-timeline")
    window.press("ctrl+1")
    wait_for_view(session, "view-project")

    window.press("ctrl+k")
    wait_for_overlay(session, hidden=False)
    window.press("Escape")
    wait_for_overlay(session, hidden=True)

    window.press("ctrl+k")
    wait_for_overlay(session, hidden=False)
    bound = session.execute(MARK_SHORTCUT_TRIGGER, TIMELINE_LABEL, SHORTCUT_TRIGGER_ID)
    assert bound == TIMELINE_DEFAULT_CHORD
    window.click(f"#{SHORTCUT_TRIGGER_ID}")
    assert CAPTURE_PROMPT in session.execute(
        "return [...document.querySelectorAll('.shortcuts-binding')].map(b => b.textContent)"
    )

    window.press("ctrl+9")
    stored = wait_until(
        "the rebinding was never stored",
        lambda: json.loads(
            session.execute("return localStorage.getItem(arguments[0])", SHORTCUTS_STORAGE_KEY)
            or "{}"
        ),
        REACTION_TIMEOUT_SECONDS,
    )
    assert stored[TIMELINE_ACTION] == REBOUND_CHORD

    window.press("Escape")
    wait_for_overlay(session, hidden=True)
    window.press("ctrl+9")
    wait_for_view(session, "view-timeline")


class FinishedBuild:
    def __init__(self, window, root, environment, output):
        self.window = window
        self.root = root
        self.environment = environment
        self.output = output
        self.jobs_file = Path(environment["IMFWIZARD_GUI_JOBS_FILE"])
        self.first_hints = []
        self.progress_after_going_back = None
        self.jobs_file_after_going_back = None
        self.second_hints = []
        self.samples = []
        self.notifications = []


# one build for the two tests below, an assertion here reports as an error
@pytest.fixture(scope="module")
def finished_build(tmp_path_factory):
    root = tmp_path_factory.mktemp("build")
    picture, sound = write_media(root, BUILD_MEDIA_SECONDS)
    output = root / "package"
    output.mkdir()
    environment = application_environment(root)
    window = open_window(environment, root / "driver.log")
    build = FinishedBuild(window, root, environment, output)
    try:
        run_the_build(build, picture, sound)
    except Exception:
        window.close()
        raise
    yield build
    window.close()


def run_the_build(build, picture, sound):
    window = build.window
    session = window.session

    # the app asked for the permission on load, so it can raise a notification
    assert session.execute("return Notification.permission") == "granted"
    session.execute(RECORD_NOTIFICATIONS)

    choose_in_dialog(window, "#import-video", picture)
    wait_until(
        "the video never reached the picture track",
        lambda: session.execute(TIMELINE_CLIP_NAMES) == [picture.name],
        IMPORT_TIMEOUT_SECONDS,
    )

    choose_in_dialog(window, "#import-audio", sound)
    wait_until(
        "the audio never reached the sound track",
        lambda: sound_track_label(session) == sound.name,
        IMPORT_TIMEOUT_SECONDS,
    )

    window.click("#prop-title")
    window.type_text(BUILD_TITLE)

    choose_in_dialog(window, "#browse-output", build.output)
    wait_until(
        "the output folder never took",
        lambda: session.property("#prop-output", "value") == str(build.output),
        IMPORT_TIMEOUT_SECONDS,
    )

    window.click("#btn-build")
    build.first_hints = hint_texts(session)
    window.click("#hints-back")
    wait_until(
        "the hints dialog stayed up",
        lambda: session.property("#hints-dialog", "hidden") is True,
        STATUS_TIMEOUT_SECONDS,
    )
    build.progress_after_going_back = session.execute(PROGRESS_STATE)
    build.jobs_file_after_going_back = build.jobs_file.exists()

    window.click("#btn-build")
    build.second_hints = hint_texts(session)
    window.click("#hints-build")

    def finished():
        build.samples.append(session.execute(PROGRESS_STATE))
        return build.samples[-1]["stage"] in FINISHED_STAGES

    wait_until("the build never finished", finished, BUILD_TIMEOUT_SECONDS)
    build.notifications = session.execute("return window.__testNotifications")


def test_the_build_shows_hints_progress_and_the_post_build_actions(finished_build):
    session = finished_build.window.session

    assert LANGUAGE_HINT in finished_build.first_hints
    assert any(
        hint.startswith(AUDIO_LEVEL_HINT_PREFIX) for hint in finished_build.first_hints
    )
    assert finished_build.progress_after_going_back["visible"] is False
    assert finished_build.jobs_file_after_going_back is False
    assert finished_build.second_hints == finished_build.first_hints

    last = finished_build.samples[-1]
    assert last["stage"] == DONE_STAGE, finished_build.samples[-3:]
    assert last["value"] == 100
    stages = [sample["stage"] for sample in finished_build.samples]
    assert ENCODE_STAGE in stages, stages
    assert any(
        0 < sample["value"] < 100 and sample["stats"] for sample in finished_build.samples
    ), finished_build.samples

    assert [notification["title"] for notification in finished_build.notifications] == [
        BUILD_NOTIFICATION_TITLE
    ]

    assert session.property("#post-build-actions", "hidden") is False
    assert session.attribute("#post-build-actions", "data-output") == str(
        finished_build.output
    )
    assert (finished_build.output / "ASSETMAP.xml").is_file()

    project_path = project_path_beside(finished_build.output)
    project = json.loads(project_path.read_text())
    assert (project["wizard"], project["form"]["title"]) == (PROJECT_WIZARD, BUILD_TITLE)
    assert project["form"]["outputDir"] == str(finished_build.output)
    assert session.execute(RECENT_PATHS) == [str(project_path)]

    session.execute(RECORD_REJECTIONS)
    assert session.execute("return window.__testRejections") == []
    finished_build.window.click("#post-build-reveal")
    refusals = wait_until(
        "the reveal never reached the desktop",
        lambda: session.execute("return window.__testRejections"),
        REVEAL_TIMEOUT_SECONDS,
    )
    assert len(refusals) == 1, refusals

    finished_build.window.click("#post-build-inspect")
    wait_for_view(session, "view-validate")
    assert session.property("#val-path", "textContent") == str(finished_build.output)

    finished_build.window.click("#post-build-play")
    wait_until(
        "the preview panel stayed hidden",
        lambda: session.property("#preview-panel", "hidden") is False,
        PREVIEW_TIMEOUT_SECONDS,
    )
    wait_until(
        "the preview never reported a duration",
        lambda: float(session.attribute("#timeline-duration", "data-raw")) > 0,
        PREVIEW_TIMEOUT_SECONDS,
    )

    jobs = stored_jobs(finished_build.jobs_file)
    assert [job["state"] for job in jobs] == ["Completed"]
    assert jobs[0]["config"]["title"] == BUILD_TITLE


def test_the_queue_the_recent_list_and_the_theme_come_back_after_a_restart(finished_build):
    finished_build.window.click("#theme-toggle")
    preferences_file = finished_build.root / XDG_DIRECTORIES["XDG_CONFIG_HOME"] / "imfwizard/preferences.json"
    wait_until(
        "the light theme was never saved",
        lambda: preferences_file.is_file() and json.loads(preferences_file.read_text())["theme"] == "light",
        STATUS_TIMEOUT_SECONDS,
    )
    finished_build.window.close()
    window = open_window(finished_build.environment, finished_build.root / "restart.log")
    try:
        session = window.session
        window.press("ctrl+6")
        wait_for_view(session, "view-jobs")

        # the panel fills the table with a placeholder row until the jobs land
        rows = wait_until(
            "the jobs table never listed the build",
            lambda: [row for row in session.execute(JOBS_ROWS) if row["state"]],
            RESTART_TIMEOUT_SECONDS,
        )
        assert [(row["title"], row["state"]) for row in rows] == [(BUILD_TITLE, "completed")]

        window.press("ctrl+1")
        wait_for_view(session, "view-project")
        assert session.execute(RECENT_PATHS) == [str(project_path_beside(finished_build.output))]
        assert "light" in body_classes(session)
        assert session.text("#theme-toggle") == "☀️"
    finally:
        window.close()


# the success path needs grok's plugin and a licence, hand tested
def test_saving_the_gpu_setting_reports_the_missing_plugin_and_stays_off(window, tmp_path):
    session = window.session
    window.press("ctrl+7")
    wait_for_view(session, "view-settings")

    window.click("#set-gpu")
    window.click("#settings-form button[type='submit']")
    status = wait_until(
        "the status never mentioned the GPU",
        lambda: status_text(session).startswith(GPU_UNAVAILABLE_PREFIX)
        and status_text(session),
        STATUS_TIMEOUT_SECONDS,
    )
    assert GPU_UNAVAILABLE_PREFIX in status
    assert session.property("#set-gpu", "checked") is False

    preferences_file = tmp_path / XDG_DIRECTORIES["XDG_CONFIG_HOME"] / "imfwizard/preferences.json"
    wait_until(
        "the preferences were never written",
        preferences_file.is_file,
        STATUS_TIMEOUT_SECONDS,
    )
    assert json.loads(preferences_file.read_text())["gpu"] is False


def test_the_settings_page_lists_the_component_versions(window):
    session = window.session
    window.press("ctrl+7")
    wait_for_view(session, "view-settings")

    rows = wait_until(
        "the component versions were never listed",
        lambda: session.execute(COMPONENT_VERSIONS),
        STATUS_TIMEOUT_SECONDS,
    )
    names = [name for name, _ in rows]
    versions = dict(rows)
    assert names == ["IMF Wizard", "PostKit", "Grok", "Grok plugin", "FFmpeg", "g2g-player"]
    assert versions["IMF Wizard"] == package_version(REPOSITORY_ROOT / "gui/src-tauri/Cargo.toml")
    assert versions["PostKit"] == package_version(REPOSITORY_ROOT / "extern/postkit/Cargo.toml")
    for name, version in rows:
        assert version and version != UNAVAILABLE_VERSION, f"{name} has no version: {version!r}"


def package_version(manifest):
    return tomllib.loads(manifest.read_text())["package"]["version"]


ID_ELEMENT = re.compile(r"<Id>urn:uuid:[0-9a-fA-F-]+</Id>")
SEGMENT_ELEMENT = re.compile(r"[ \t]*<Segment>.*?</Segment>\n", re.DOTALL)


class PlayablePackage:
    def __init__(self, directory, project_path):
        self.directory = directory
        self.project_path = project_path
        self.segments = image_resources(only_cpl(directory))


def only_cpl(directory):
    found = sorted(directory.glob("CPL_*.xml"))
    assert len(found) == 1, found
    return found[0]


def named(parent, name):
    return [node for node in parent.iter() if node.tag.rsplit("}", 1)[-1] == name]


def only_text(parent, name):
    found = named(parent, name)
    assert len(found) == 1, f"{len(found)} {name} elements in {parent.tag}"
    return found[0].text.strip()


# what each segment's picture plays, as (frames, frames per second)
def image_resources(cpl_path):
    resources = []
    for segment in named(ElementTree.parse(cpl_path).getroot(), "Segment"):
        resource = named(named(segment, "MainImageSequence")[0], "Resource")[0]
        numerator, denominator = only_text(resource, "EditRate").split()
        resources.append(
            (
                int(only_text(resource, "SourceDuration")),
                round(int(numerator) / int(denominator)),
            )
        )
    return resources


def sha1_base64(path):
    return base64.b64encode(hashlib.sha1(path.read_bytes()).digest()).decode()


def halves(frames):
    first = frames // 2
    return ((0, first), (first, frames - first))


# the one segment the CLI writes, twice, each half playing the span of the same
# track file the other leaves alone
def halved_segments(segment_xml, frames):
    segments = []
    for entry_point, duration in halves(frames):
        half = ID_ELEMENT.sub(lambda _: f"<Id>urn:uuid:{uuid.uuid4()}</Id>", segment_xml)
        segments.append(
            half.replace(
                f"<SourceDuration>{frames}</SourceDuration>",
                f"<EntryPoint>{entry_point}</EntryPoint>\n"
                f"              <SourceDuration>{duration}</SourceDuration>",
            )
        )
    return "".join(segments)


def write_two_segment_cpl(directory, frames):
    original = only_cpl(directory)
    text = original.read_text()
    composition_id = ID_ELEMENT.search(text).group(0)
    segment = SEGMENT_ELEMENT.search(text).group(0)

    new_id = str(uuid.uuid4())
    text = text.replace(segment, halved_segments(segment, frames))
    text = text.replace(composition_id, f"<Id>urn:uuid:{new_id}</Id>", 1)
    new_cpl = directory / f"CPL_{new_id}.xml"
    new_cpl.write_text(text)
    original.unlink()

    old_id = composition_id.removeprefix("<Id>urn:uuid:").removesuffix("</Id>")
    restate_assetmap(directory, original.name, new_cpl.name, old_id, new_id)
    restate_pkl(directory, new_cpl, old_id, new_id)


# both the app's CPL list and the player read the ASSETMAP, so the halved CPL
# has to be the one it names
def restate_assetmap(directory, old_name, new_name, old_id, new_id):
    assetmap = directory / "ASSETMAP.xml"
    assetmap.write_text(
        assetmap.read_text().replace(old_name, new_name).replace(old_id, new_id)
    )


def restate_pkl(directory, cpl_path, old_id, new_id):
    pkl = next(directory.glob("PKL_*.xml"))
    text = pkl.read_text()
    asset = re.search(
        rf"<Asset>\s*<Id>urn:uuid:{old_id}</Id>.*?</Asset>", text, re.DOTALL
    ).group(0)
    stated = asset.replace(old_id, new_id)
    stated = re.sub(r"<Hash>[^<]*</Hash>", f"<Hash>{sha1_base64(cpl_path)}</Hash>", stated)
    stated = re.sub(r"<Size>\d+</Size>", f"<Size>{cpl_path.stat().st_size}</Size>", stated)
    pkl.write_text(text.replace(asset, stated))


# one encode for both playback tests, an assertion here reports as an error
@pytest.fixture(scope="module")
def single_segment_imp(tmp_path_factory):
    root = tmp_path_factory.mktemp("playback")
    picture, sound = write_media(root, PLAYBACK_MEDIA_SECONDS)
    output = root / "single-segment"
    created = subprocess.run(
        (
            str(cli_binary()),
            "create",
            "--title", PLAYBACK_TITLE,
            "--video", str(picture),
            "--audio", str(sound),
            "--output", str(output),
        ),
        capture_output=True,
        text=True,
        timeout=CREATE_TIMEOUT_SECONDS,
    )
    assert created.returncode == 0, created.stderr[-4000:]
    return PlayablePackage(output, write_project_beside(output, PLAYBACK_TITLE))


# the CLI has no split option, so the two segments are written over a copy
@pytest.fixture(scope="module")
def two_segment_imp(single_segment_imp, tmp_path_factory):
    directory = tmp_path_factory.mktemp("crossing") / "two-segment"
    shutil.copytree(single_segment_imp.directory, directory)
    frames, _ = single_segment_imp.segments[0]
    write_two_segment_cpl(directory, frames)
    return PlayablePackage(directory, write_project_beside(directory, PLAYBACK_TITLE))


# the label timeline.js writes into .segment-duration
def timecode_short(seconds):
    if seconds <= 0:
        return "0:00"
    hours = int(seconds // 3600)
    minutes = int(seconds % 3600 // 60)
    whole_seconds = int(seconds % 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{whole_seconds:02d}"
    return f"{minutes}:{whole_seconds:02d}"


def expected_segments(segments):
    return [
        {"index": str(index), "duration": timecode_short(frames / fps)}
        for index, (frames, fps) in enumerate(segments)
    ]


def segments_on_track(session, track):
    return session.execute(SEGMENTS, f"#timeline-{track}")


def listed_segments(session, track):
    found = wait_until(
        f"the {track} track never listed a segment",
        lambda: segments_on_track(session, track) or None,
        OPEN_TIMEOUT_SECONDS,
    )
    return [
        {key: value for key, value in segment.items() if key != "active"}
        for segment in found
    ]


def segment_is_active(session, track, index):
    return any(
        segment["active"] and segment["index"] == str(index)
        for segment in segments_on_track(session, track)
    )


def composition_seconds(segments):
    return sum(frames / fps for frames, fps in segments)


def preview_title(session):
    return session.property("#preview-title", "textContent")


# what the scrubber says the player holds, in seconds
def reported_duration(session):
    return float(session.attribute("#timeline-duration", "data-raw"))


# guikit builds the dialog on the first ask, so before that there is no element
def text_dialog_open(session):
    return session.find(TEXT_DIALOG) is not None and session.property(
        TEXT_DIALOG, "open"
    )


def open_the_timeline(window, package):
    choose_in_dialog(window, "#btn-open-imp", package.directory)
    window.press("ctrl+2")
    wait_for_view(window.session, "view-timeline")


def start_the_preview(window):
    session = window.session
    window.click("#btn-preview")
    wait_until(
        "the preview panel stayed hidden",
        lambda: session.property("#preview-panel", "hidden") is False,
        PREVIEW_TIMEOUT_SECONDS,
    )
    wait_until(
        "the preview never reported a duration",
        lambda: reported_duration(session) > 0,
        PREVIEW_TIMEOUT_SECONDS,
    )
    wait_until(
        "the transport never came on",
        lambda: session.property("#timeline-play-btn", "disabled") is False,
        PREVIEW_TIMEOUT_SECONDS,
    )


def test_the_timeline_lists_one_segment_and_plays_the_imp_to_the_end(
    window, single_segment_imp
):
    session = window.session
    segments = single_segment_imp.segments
    assert len(segments) == 1, segments

    # opening a project clears the preview selection
    window.click("#btn-project-menu")
    choose_in_dialog(window, "#btn-project-open", single_segment_imp.project_path)
    wait_until(
        "the opened project never reached the Recent list",
        lambda: session.find(".recent-retitle"),
        REACTION_TIMEOUT_SECONDS,
    )
    open_the_timeline(window, single_segment_imp)
    assert listed_segments(session, "picture") == expected_segments(segments)
    assert listed_segments(session, "sound") == expected_segments(segments)

    assert session.property("#timeline-play-btn", "disabled") is True
    # the panel is hidden until the first load, and a hidden element renders no text
    assert preview_title(session) == PREVIEW_DEFAULT_TITLE

    start_the_preview(window)
    assert preview_title(session).endswith(single_segment_imp.directory.name)
    assert session.property("#btn-preview", "disabled") is True

    started = session.execute(PLAYHEAD_LEFT)
    assert started is not None, "the ruler has no playhead"
    wait_until(
        "the playhead never moved",
        lambda: session.execute(PLAYHEAD_LEFT) > started,
        PLAYHEAD_TIMEOUT_SECONDS,
    )

    whole = composition_seconds(segments)
    frame_seconds = 1 / segments[0][1]
    assert reported_duration(session) == pytest.approx(whole, abs=frame_seconds)

    # once playback runs out the panel holds nothing that is previewing, so the
    # button offers the IMP again
    wait_while_playing(
        "the Preview button never came back at the end of the composition",
        lambda: session.property("#btn-preview", "disabled") is False,
        session,
    )
    # the play button is how the IMP is played again from the start
    assert session.property("#timeline-play-btn", "disabled") is False
    assert reported_duration(session) == pytest.approx(whole, abs=frame_seconds)

    # the retitle box is the app's own dialog, which the preview surface would
    # cover if it were the webview's prompt
    window.press("ctrl+1")
    wait_for_view(session, "view-project")
    window.click("#btn-project-menu")
    window.click(".recent-retitle")
    wait_until(
        "the retitle dialog never opened",
        lambda: text_dialog_open(session) is True,
        REACTION_TIMEOUT_SECONDS,
    )
    assert (
        session.property(f"{TEXT_DIALOG} input", "value")
        == single_segment_imp.directory.name
    )

    window.press("Escape")
    wait_until(
        "the retitle dialog stayed open",
        lambda: text_dialog_open(session) is False,
        REACTION_TIMEOUT_SECONDS,
    )


def test_the_timeline_follows_playback_across_two_segments(window, two_segment_imp):
    session = window.session
    segments = two_segment_imp.segments
    assert len(segments) == 2, segments

    open_the_timeline(window, two_segment_imp)
    assert listed_segments(session, "picture") == expected_segments(segments)
    assert listed_segments(session, "sound") == expected_segments(segments)

    start_the_preview(window)
    first_fps = segments[0][1]
    wait_while_playing(
        "playback never reached the second segment",
        lambda: segment_is_active(session, "picture", 1),
        session,
    )

    frame_seconds = 1 / first_fps
    # one segment's picture loaded behind the panel would halve this duration
    assert reported_duration(session) == pytest.approx(
        composition_seconds(segments), abs=frame_seconds
    )
    assert session.property("#timeline-play-btn", "disabled") is False

    tick = session.execute(MARK_TICK, SEEK_TICK_LEFT_PERCENT, SEEK_TICK_ID)
    assert tick is not None, "the ruler has no tick to seek to"
    window.click(f"#{SEEK_TICK_ID}")
    wait_until(
        f"the seek to {tick} never moved playback back into the first segment",
        lambda: segment_is_active(session, "picture", 0),
        REACTION_TIMEOUT_SECONDS,
    )
    assert reported_duration(session) == pytest.approx(
        composition_seconds(segments), abs=frame_seconds
    )


TIMELINE_CLIP = '#timeline-editor .timeline-editor-clip[data-clip-index="{}"]'
TIMELINE_IN_FIELD = '#timeline-editor input[data-field="in"]'
TIMELINE_OUT_FIELD = '#timeline-editor input[data-field="out"]'
SPLIT_SEGMENT_BUTTON = '#timeline-editor [data-action="split-reel"]'
NEXT_FIELD_KEY = "Tab"
SELECT_ALL_CHORD = "ctrl+a"
TIMELINE_TITLE = "Timeline End To End"
EACH_CLIP_SECONDS = 2
WHOLE_CLIP = ("00:00:00:00", f"00:00:{EACH_CLIP_SECONDS:02d}:00")
FIRST_CLIP_OUT = "00:00:01:12"
FIRST_CLIP_OUT_FRAME = 36
SECOND_CLIP_IN = "00:00:00:12"
SECOND_CLIP_OUT = "00:00:01:18"
SECOND_CLIP_IN_FRAME = 12
SECOND_CLIP_OUT_FRAME = 42
KEPT_FRAMES = [FIRST_CLIP_OUT_FRAME, SECOND_CLIP_OUT_FRAME - SECOND_CLIP_IN_FRAME]
TIMELINE_SECONDS = sum(KEPT_FRAMES) / FIXTURE_FPS

CLIP_TITLES = """
return [...document.querySelectorAll("#timeline-editor .timeline-editor-clip")].map((clip) => clip.title);
"""

# the middle of an element's first frame, which the editor reads as the clip's first frame
FIRST_FRAME_OF_CLIP = """
const clip = document.querySelector(arguments[0]);
clip.scrollIntoView({ block: "center" });
const box = clip.getBoundingClientRect();
return [box.left + box.width / arguments[1] / 2, box.top + box.height / 2];
"""


def write_picture(path, seconds):
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"testsrc2=size={FIXTURE_SIZE}:rate={FIXTURE_FPS}:duration={seconds}",
        "-frames:v", str(round(FIXTURE_FPS * seconds)),
        "-c:v", "ffv1",
        str(path),
    )
    return path


def write_sound(path, seconds):
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"sine=frequency=1000:sample_rate=48000:duration={seconds}",
        "-c:a", "pcm_s24le",
        str(path),
    )
    return path


def clip_title(name, in_timecode, out_timecode):
    return f"{name}, {in_timecode} to {out_timecode}"


def replace_field_text(window, css, text):
    window.click(css)
    window.press(SELECT_ALL_CHORD)
    window.type_text(text)


def set_clip_range(window, index, in_timecode, out_timecode):
    window.click(TIMELINE_CLIP.format(index))
    replace_field_text(window, TIMELINE_IN_FIELD, in_timecode)
    window.press(NEXT_FIELD_KEY)
    replace_field_text(window, TIMELINE_OUT_FIELD, out_timecode)
    window.press(NEXT_FIELD_KEY)


# a trim leaves the clips after it where they were
def start_the_second_clip_where_the_first_ends(window):
    replace_field_text(window, TIMELINE_START_FIELD, FIRST_CLIP_OUT)
    window.press(NEXT_FIELD_KEY)
    wait_until(
        "the second clip never took its start",
        lambda: window.session.property(TIMELINE_START_FIELD, "value") == FIRST_CLIP_OUT,
        REACTION_TIMEOUT_SECONDS,
    )


def click_first_frame_of_clip(window, css, kept_frames):
    x, y = window.session.execute(FIRST_FRAME_OF_CLIP, css, kept_frames)
    xdotool(
        "mousemove", str(window.origin[0] + round(x)), str(window.origin[1] + round(y)), "click", "1"
    )
    time.sleep(INPUT_SETTLE_SECONDS)


def turn_off_verify_after_build(window):
    session = window.session
    window.press("ctrl+7")
    wait_for_view(session, "view-settings")
    window.click("#set-verify-after-build")
    assert session.property("#set-verify-after-build", "checked") is False
    window.click("#settings-form button[type='submit']")
    wait_until(
        "the settings were never saved",
        lambda: status_text(session) == "Settings saved",
        STATUS_TIMEOUT_SECONDS,
    )
    window.press("ctrl+1")
    wait_for_view(session, "view-project")


UNREADABLE_VIDEO = "unreadable.mov"
NOT_ADDED_TITLE = f"{UNREADABLE_VIDEO} was not added"


def test_a_video_whose_length_cannot_be_read_is_not_added(window, tmp_path):
    session = window.session
    video = tmp_path / UNREADABLE_VIDEO
    video.write_bytes(b"not a video")

    choose_in_dialog(window, "#import-video", video)
    wait_until(
        "no dialog named the video that was not added",
        lambda: NOT_ADDED_TITLE in {window_name(window_id) for window_id in visible_windows()},
        IMPORT_TIMEOUT_SECONDS,
    )
    assert session.execute(ASSET_ID_NAMED, UNREADABLE_VIDEO) is None
    assert session.execute(CLIP_TITLES) == []
    assert status_text(session).startswith(f"Could not read the length of {UNREADABLE_VIDEO}: ")


def test_two_clips_with_trims_and_a_segment_start_build_a_two_segment_imp(window, tmp_path):
    session = window.session
    # TODO: dcpdoctor reads each segment's sequence as a virtual track of its own and fails the verify
    turn_off_verify_after_build(window)
    media = tmp_path / "media"
    media.mkdir()
    first = write_picture(media / "first.mov", EACH_CLIP_SECONDS)
    second = write_picture(media / "second.mov", EACH_CLIP_SECONDS)
    sound = write_sound(media / "timeline.wav", TIMELINE_SECONDS)
    package = tmp_path / "package"
    package.mkdir()

    choose_in_dialog(window, "#import-video", first)
    choose_in_dialog(window, "#import-video", second)
    choose_in_dialog(window, "#import-audio", sound)
    wait_until(
        "the two clips never took their sources' lengths",
        lambda: session.execute(CLIP_TITLES)
        == [clip_title(first.name, *WHOLE_CLIP), clip_title(second.name, *WHOLE_CLIP)],
        IMPORT_TIMEOUT_SECONDS,
    )
    assert sound_track_label(session) == sound.name
    assert session.property("#prop-trim-start", "disabled") is True
    assert session.property("#prop-clip-length-hint", "hidden") is False

    set_clip_range(window, 0, WHOLE_CLIP[0], FIRST_CLIP_OUT)
    set_clip_range(window, 1, SECOND_CLIP_IN, SECOND_CLIP_OUT)
    start_the_second_clip_where_the_first_ends(window)
    wait_until(
        "the clips never took their in and out points",
        lambda: session.execute(CLIP_TITLES)
        == [
            clip_title(first.name, WHOLE_CLIP[0], FIRST_CLIP_OUT),
            clip_title(second.name, SECOND_CLIP_IN, SECOND_CLIP_OUT),
        ],
        REACTION_TIMEOUT_SECONDS,
    )
    click_first_frame_of_clip(window, TIMELINE_CLIP.format(1), KEPT_FRAMES[1])
    assert session.text(SPLIT_SEGMENT_BUTTON) == "Split segment here"
    window.click(SPLIT_SEGMENT_BUTTON)

    window.click("#prop-title")
    window.type_text(TIMELINE_TITLE)
    choose_in_dialog(window, "#browse-output", package)
    wait_until(
        "the output folder never took",
        lambda: session.property("#prop-output", "value") == str(package),
        IMPORT_TIMEOUT_SECONDS,
    )
    window.click("#btn-build")
    hints = hint_texts(session)
    assert LANGUAGE_HINT in hints, hints
    window.click("#hints-build")
    wait_until(
        "the build never finished",
        lambda: session.property("#progress-stage", "textContent") in FINISHED_STAGES,
        CREATE_TIMEOUT_SECONDS,
    )
    assert session.property("#progress-stage", "textContent") == DONE_STAGE, status_text(session)

    assert image_resources(only_cpl(package)) == [(frames, FIXTURE_FPS) for frames in KEPT_FRAMES]
    built = json.loads(project_path_beside(package).read_text())
    assert built["version"] == PROJECT_FILE_VERSION
    timeline = built["form"]["project"]["compositions"][0]["timeline"]
    assert [(clip["inFrame"], clip["outFrame"]) for clip in timeline["clips"]] == [
        (0, FIRST_CLIP_OUT_FRAME),
        (SECOND_CLIP_IN_FRAME, SECOND_CLIP_OUT_FRAME),
    ]
    assert timeline["reelStarts"] == [FIRST_CLIP_OUT_FRAME]


LAYER_ROW = '#timeline-editor .timeline-editor-track[data-layer="{}"] .timeline-editor-track-content'
TIMELINE_START_FIELD = '#timeline-editor input[data-field="start"]'
SELECTED_CLIP_NAME = "#timeline-editor .timeline-editor-clip-name"
LAYERED_TITLE = "Layered End To End"
BASE_CLIP_SECONDS = 2
OVERLAY_SECONDS = 1
OVERLAY_START = "00:00:00:12"
OVERLAY_START_FRAME = 12
OVERLAY_FRAMES = OVERLAY_SECONDS * FIXTURE_FPS
BASE_FRAMES = BASE_CLIP_SECONDS * FIXTURE_FPS
# the drop lands a quarter of the way along the empty row
DROP_FRACTION = 0.25

# the editor draws the top layer's row first
CLIP_LAYERS = """
return [...document.querySelectorAll("#timeline-editor .timeline-editor-clip")]
  .map((clip) => [clip.title, Number(clip.closest("[data-layer]").dataset.layer)]);
"""

CLIP_AND_ROW_POINTS = """
const clip = document.querySelector(arguments[0]);
clip.scrollIntoView({ block: "center" });
const clipBox = clip.getBoundingClientRect();
const rowBox = document.querySelector(arguments[1]).getBoundingClientRect();
return [
  [clipBox.left + clipBox.width / 2, clipBox.top + clipBox.height / 2],
  [rowBox.left + rowBox.width * arguments[2], rowBox.top + rowBox.height / 2],
];
"""


# red over the left half and transparent over the right, in a QuickTime PNG video
def write_half_red_overlay(path, seconds):
    width, height = FIXTURE_SIZE.split("x")
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"color=c=red:size={int(width) // 2}x{height}:rate={FIXTURE_FPS}:duration={seconds}",
        "-vf", f"format=rgba,pad={width}:{height}:0:0:color=black@0",
        "-c:v", "png", "-pix_fmt", "rgba",
        str(path),
    )
    return path


# a real pointer drag, which the editor reads as pointer events
def drag_clip_onto_row(window, clip_css, row_css):
    (clip_x, clip_y), (row_x, row_y) = window.session.execute(
        CLIP_AND_ROW_POINTS, clip_css, row_css, DROP_FRACTION
    )
    origin_x, origin_y = window.origin
    xdotool(
        "mousemove", str(origin_x + round(clip_x)), str(origin_y + round(clip_y)),
        "mousedown", "1",
        "sleep", str(INPUT_SETTLE_SECONDS),
        "mousemove", str(origin_x + round((clip_x + row_x) / 2)), str(origin_y + round((clip_y + row_y) / 2)),
        "sleep", str(INPUT_SETTLE_SECONDS),
        "mousemove", str(origin_x + round(row_x)), str(origin_y + round(row_y)),
        "sleep", str(INPUT_SETTLE_SECONDS),
        "mouseup", "1",
    )
    time.sleep(INPUT_SETTLE_SECONDS)


# what each resource of the one segment's picture plays, in frames
def segment_image_durations(cpl_path):
    [segment] = named(ElementTree.parse(cpl_path).getroot(), "Segment")
    resources = named(named(segment, "MainImageSequence")[0], "Resource")
    return [int(only_text(resource, "SourceDuration")) for resource in resources]


def test_a_clip_with_alpha_dragged_onto_a_layer_builds_a_track_file_a_stretch(window, tmp_path):
    session = window.session
    media = tmp_path / "media"
    media.mkdir()
    base, _ = write_media(media, BASE_CLIP_SECONDS)
    overlay = write_half_red_overlay(media / "titles.mov", OVERLAY_SECONDS)
    package = tmp_path / "package"
    package.mkdir()
    base_title = clip_title(base.name, "00:00:00:00", f"00:00:{BASE_CLIP_SECONDS:02d}:00")
    overlay_title = clip_title(overlay.name, "00:00:00:00", f"00:00:{OVERLAY_SECONDS:02d}:00")

    choose_in_dialog(window, "#import-video", base)
    choose_in_dialog(window, "#import-video", overlay)
    wait_until(
        "the two clips never took their sources' lengths on layer 0",
        lambda: session.execute(CLIP_LAYERS) == [[base_title, 0], [overlay_title, 0]],
        IMPORT_TIMEOUT_SECONDS,
    )

    drag_clip_onto_row(window, TIMELINE_CLIP.format(1), LAYER_ROW.format(1))
    wait_until(
        "the dragged clip never moved onto layer 1",
        lambda: session.execute(CLIP_LAYERS) == [[overlay_title, 1], [base_title, 0]],
        REACTION_TIMEOUT_SECONDS,
    )
    window.click(TIMELINE_CLIP.format(0))
    wait_until(
        "a click never selected the clip on layer 0",
        lambda: session.property(SELECTED_CLIP_NAME, "textContent") == base.name,
        REACTION_TIMEOUT_SECONDS,
    )
    window.click(TIMELINE_CLIP.format(1))
    wait_until(
        "a click never selected the clip on layer 1",
        lambda: session.property(SELECTED_CLIP_NAME, "textContent") == overlay.name,
        REACTION_TIMEOUT_SECONDS,
    )
    replace_field_text(window, TIMELINE_START_FIELD, OVERLAY_START)
    window.press(NEXT_FIELD_KEY)
    wait_until(
        "the clip on layer 1 never took its start",
        lambda: session.property(TIMELINE_START_FIELD, "value") == OVERLAY_START,
        REACTION_TIMEOUT_SECONDS,
    )

    window.click("#prop-title")
    window.type_text(LAYERED_TITLE)
    choose_in_dialog(window, "#browse-output", package)
    wait_until(
        "the output folder never took",
        lambda: session.property("#prop-output", "value") == str(package),
        IMPORT_TIMEOUT_SECONDS,
    )
    window.click("#btn-build")
    hints = hint_texts(session)
    assert f"clip 1 ({base.name}): {LANGUAGE_HINT}" in hints, hints
    window.click("#hints-build")
    wait_until(
        "the build never finished",
        lambda: session.property("#progress-stage", "textContent") in FINISHED_STAGES,
        CREATE_TIMEOUT_SECONDS,
    )
    assert session.property("#progress-stage", "textContent") == DONE_STAGE, status_text(session)

    assert segment_image_durations(only_cpl(package)) == [
        OVERLAY_START_FRAME,
        OVERLAY_FRAMES,
        BASE_FRAMES - OVERLAY_START_FRAME - OVERLAY_FRAMES,
    ]
    built = json.loads(project_path_beside(package).read_text())
    clips = built["form"]["project"]["compositions"][0]["timeline"]["clips"]
    assert [(clip["start"], clip["layer"], clip["sound"]["kind"]) for clip in clips] == [
        (0, 0, "embedded"),
        (OVERLAY_START_FRAME, 1, "none"),
    ]


STILL_HOLD = ("00:00:00:00", "00:00:05:00")
SEQUENCE_IMAGES = 12
ASSET_METAS = """
return [...document.querySelectorAll("#asset-list .asset-meta")].map((meta) => meta.textContent);
"""


def write_image_sequence(directory, images):
    directory.mkdir()
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"testsrc2=size={FIXTURE_SIZE}:rate={FIXTURE_FPS}",
        "-frames:v", str(images),
        str(directory / "frame%04d.png"),
    )
    return directory


def test_a_still_and_an_image_sequence_import_as_a_held_clip_and_a_counted_one(window, tmp_path):
    session = window.session
    media = tmp_path / "media"
    media.mkdir()
    still = media / "card.png"
    run_ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={FIXTURE_SIZE}", "-frames:v", "1", str(still))
    sequence = write_image_sequence(media / "sequence", SEQUENCE_IMAGES)

    choose_in_dialog(window, "#import-video", still)
    choose_in_dialog(window, "#import-image-sequence", sequence)
    wait_until(
        "the still never took a 5 second hold and the sequence its image count",
        lambda: session.execute(CLIP_TITLES)
        == [
            clip_title(still.name, *STILL_HOLD),
            clip_title(sequence.name, "00:00:00:00", f"00:00:00:{SEQUENCE_IMAGES:02d}"),
        ],
        IMPORT_TIMEOUT_SECONDS,
    )
    asset_size = FIXTURE_SIZE.replace("x", "\u00d7")
    wait_until(
        "the sequence asset never showed its size beside its image count",
        lambda: session.execute(ASSET_METAS)
        == [asset_size, f"{asset_size} {SEQUENCE_IMAGES} frames"],
        IMPORT_TIMEOUT_SECONDS,
    )

    window.click(TIMELINE_CLIP.format(0))
    wait_until(
        "a click never selected the still",
        lambda: session.property(SELECTED_CLIP_NAME, "textContent") == still.name,
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.property(TIMELINE_IN_FIELD, "disabled") is True
    assert session.property(TIMELINE_OUT_FIELD, "disabled") is False


FOLLOWED_CLIP_SECONDS = 10
FOLLOWED_CLIP_SIZE = "640x360"
PREVIEW_SEEK_SECONDS = 5
EDITOR_PLAYHEAD_HALFWAY = "* 0.5)"
# where on the clip the click lands, and the source second the preview has to reach
CLIP_CLICK_FRACTION = 0.75
CLICKED_SECONDS = FOLLOWED_CLIP_SECONDS * CLIP_CLICK_FRACTION
SEEK_TOLERANCE_SECONDS = 0.25

PREVIEW_METADATA = """
return window.__TAURI_INTERNALS__.invoke("preview_get_metadata").then((text) => JSON.parse(text));
"""

PREVIEW_PLAY_PAUSE = """
return window.__TAURI_INTERNALS__.invoke("preview_play_pause").then(() => true);
"""

# what the preview's scrubber sends while it is dragged
PREVIEW_SEEK = """
return window.__TAURI_INTERNALS__.invoke("preview_seek_absolute", {seconds: arguments[0]}).then(() => true);
"""

EDITOR_PLAYHEAD_LEFT = """
return document.querySelector("#timeline-editor .timeline-editor-playhead")?.style.left ?? null;
"""

POINT_ALONG_CLIP = """
const clip = document.querySelector(arguments[0]);
clip.scrollIntoView({ block: "center" });
const box = clip.getBoundingClientRect();
return [box.left + box.width * arguments[1], box.top + box.height / 2];
"""


TRIM_START_FIELD = "#prop-trim-start"
TRIM_START = "12f"
TRIM_START_TIMECODE = "00:00:00:12"


def test_the_timeline_editor_and_the_preview_follow_each_other(window, tmp_path):
    session = window.session
    picture = tmp_path / "source.mov"
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"testsrc2=size={FOLLOWED_CLIP_SIZE}:rate={FIXTURE_FPS}:duration={FOLLOWED_CLIP_SECONDS}",
        "-c:v", "ffv1",
        str(picture),
    )

    choose_in_dialog(window, "#import-video", picture)
    whole_clip = ("00:00:00:00", f"00:00:{FOLLOWED_CLIP_SECONDS:02d}:00")
    wait_until(
        "the clip never took its source's length",
        lambda: session.execute(CLIP_TITLES) == [clip_title(picture.name, *whole_clip)],
        IMPORT_TIMEOUT_SECONDS,
    )
    pick_asset(window, picture.name)
    window.click("#btn-preview")
    wait_until(
        "the preview never reported a duration",
        lambda: session.execute(PREVIEW_METADATA)["duration"] > 0,
        PREVIEW_TIMEOUT_SECONDS,
    )
    # the preview plays on load, so the playhead only passes through halfway
    session.execute(PREVIEW_PLAY_PAUSE)
    wait_until(
        "the preview never paused",
        lambda: session.execute(PREVIEW_METADATA)["paused"],
        REACTION_TIMEOUT_SECONDS,
    )

    session.execute(PREVIEW_SEEK, PREVIEW_SEEK_SECONDS)
    wait_until(
        "the timeline playhead never followed the preview",
        lambda: (session.execute(EDITOR_PLAYHEAD_LEFT) or "").endswith(EDITOR_PLAYHEAD_HALFWAY),
        REACTION_TIMEOUT_SECONDS,
    )

    x, y = session.execute(POINT_ALONG_CLIP, TIMELINE_CLIP.format(0), CLIP_CLICK_FRACTION)
    xdotool(
        "mousemove", str(window.origin[0] + round(x)), str(window.origin[1] + round(y)), "click", "1"
    )
    wait_until(
        "a click on the clip never seeked the preview",
        lambda: abs(session.execute(PREVIEW_METADATA)["position"] - CLICKED_SECONDS)
        <= SEEK_TOLERANCE_SECONDS,
        REACTION_TIMEOUT_SECONDS,
    )

    replace_field_text(window, TRIM_START_FIELD, TRIM_START)
    window.press(NEXT_FIELD_KEY)
    wait_until(
        "Trim From Start never moved the clip's in point, which the timeline preview plays from",
        lambda: session.execute(CLIP_TITLES) == [clip_title(picture.name, TRIM_START_TIMECODE, whole_clip[1])],
        REACTION_TIMEOUT_SECONDS,
    )


PROPERTIES_HANDLE = "#properties-resize-handle"
PROPERTIES_COLLAPSED_CLASS = "properties-collapsed"
PROPERTIES_COLLAPSED_STORAGE_KEY = "imfwizard-properties-collapsed"
SHOW_PROPERTIES_LABEL = "Show Properties"
RESIZE_PROPERTIES_LABEL = "Resize Properties"

PROPERTIES_STATE = """
return {
  collapsed: document.querySelector("#view-project .workspace").classList.contains(arguments[1]),
  displayed: getComputedStyle(document.getElementById("properties")).display !== "none",
  label: document.querySelector(arguments[0]).getAttribute("aria-label"),
  stored: localStorage.getItem(arguments[2]),
};
"""


def properties_state(session):
    return session.execute(
        PROPERTIES_STATE, PROPERTIES_HANDLE, PROPERTIES_COLLAPSED_CLASS, PROPERTIES_COLLAPSED_STORAGE_KEY
    )


def test_enter_on_the_properties_handle_hides_and_shows_the_panel(window):
    session = window.session
    wait_for_view(session, "view-project")
    assert properties_state(session) == {
        "collapsed": False, "displayed": True, "label": RESIZE_PROPERTIES_LABEL, "stored": None,
    }

    session.execute("document.querySelector(arguments[0]).focus()", PROPERTIES_HANDLE)
    window.press(CONFIRM_KEY)
    wait_until(
        "Enter on the handle never hid the Properties panel",
        lambda: properties_state(session)["collapsed"],
        REACTION_TIMEOUT_SECONDS,
    )
    assert properties_state(session) == {
        "collapsed": True, "displayed": False, "label": SHOW_PROPERTIES_LABEL, "stored": "1",
    }

    window.press(CONFIRM_KEY)
    wait_until(
        "Enter on the handle never brought the Properties panel back",
        lambda: not properties_state(session)["collapsed"],
        REACTION_TIMEOUT_SECONDS,
    )
    assert properties_state(session) == {
        "collapsed": False, "displayed": True, "label": RESIZE_PROPERTIES_LABEL, "stored": None,
    }


PLAY_WHOLE_TIMELINE_BOX = '#timeline-editor [data-action="play-whole-timeline"]'


def tick_play_whole_timeline(window):
    window.click(PLAY_WHOLE_TIMELINE_BOX)
    wait_until(
        "the Play whole timeline box never ticked",
        lambda: window.session.property(PLAY_WHOLE_TIMELINE_BOX, "checked") is True,
        REACTION_TIMEOUT_SECONDS,
    )


FRAME_SECONDS = 1 / FIXTURE_FPS


def test_play_timeline_plays_the_trimmed_clips_back_to_back(window, tmp_path):
    session = window.session
    media = tmp_path / "media"
    media.mkdir()
    first = write_picture(media / "first.mov", EACH_CLIP_SECONDS)
    second = write_picture(media / "second.mov", EACH_CLIP_SECONDS)
    sound = write_sound(media / "timeline.wav", TIMELINE_SECONDS)

    choose_in_dialog(window, "#import-video", first)
    choose_in_dialog(window, "#import-video", second)
    choose_in_dialog(window, "#import-audio", sound)
    wait_until(
        "the two clips never took their sources' lengths",
        lambda: session.execute(CLIP_TITLES)
        == [clip_title(first.name, *WHOLE_CLIP), clip_title(second.name, *WHOLE_CLIP)],
        IMPORT_TIMEOUT_SECONDS,
    )
    set_clip_range(window, 0, WHOLE_CLIP[0], FIRST_CLIP_OUT)
    set_clip_range(window, 1, SECOND_CLIP_IN, SECOND_CLIP_OUT)
    start_the_second_clip_where_the_first_ends(window)
    wait_until(
        "the clips never took their in and out points",
        lambda: session.execute(CLIP_TITLES)
        == [
            clip_title(first.name, WHOLE_CLIP[0], FIRST_CLIP_OUT),
            clip_title(second.name, SECOND_CLIP_IN, SECOND_CLIP_OUT),
        ],
        REACTION_TIMEOUT_SECONDS,
    )
    playhead_before = session.execute(EDITOR_PLAYHEAD_LEFT)

    tick_play_whole_timeline(window)
    window.click("#btn-preview")
    wait_until(
        "the preview never reported the timeline's duration",
        lambda: reported_duration(session) > 0,
        PREVIEW_TIMEOUT_SECONDS,
    )
    assert reported_duration(session) == pytest.approx(TIMELINE_SECONDS)
    assert session.execute(PREVIEW_METADATA)["duration"] == pytest.approx(TIMELINE_SECONDS, abs=FRAME_SECONDS)
    wait_until(
        "the editor playhead never moved with the timeline",
        lambda: session.execute(EDITOR_PLAYHEAD_LEFT) != playhead_before,
        PLAYHEAD_TIMEOUT_SECONDS,
    )
    wait_until(
        "the timeline never played into the second clip",
        lambda: session.execute(PREVIEW_METADATA).get("timeline_clip_index") == 1,
        PLAYHEAD_TIMEOUT_SECONDS,
    )


SWAP_CLIP_SECONDS = 10
SWAP_CLIP_FRAMES = SWAP_CLIP_SECONDS * FIXTURE_FPS
SWAP_SECOND_CLIP_IN = "00:00:00:12"
SWAP_SECOND_CLIP_IN_FRAME = 12
SWAP_TIMELINE_FRAMES = 2 * SWAP_CLIP_FRAMES - SWAP_SECOND_CLIP_IN_FRAME
SWAP_SOURCE_SECONDS = 1
# the second clip starts where the first ends, at its source frame 12
SWAP_PLAYHEAD_FRAME = SWAP_CLIP_FRAMES + SWAP_SOURCE_SECONDS * FIXTURE_FPS - SWAP_SECOND_CLIP_IN_FRAME
TIMELINE_PREVIEW_TITLE = "Preview: Main timeline"
# a swap that toggled play or pause shows it within a poll or two of the load
TRANSPORT_HOLD_SECONDS = 1


def editor_playhead_frame(session):
    left = session.execute(EDITOR_PLAYHEAD_LEFT)
    return round(float(left.rsplit("* ", 1)[1].rstrip(")")) * SWAP_TIMELINE_FRAMES)


def preview_paused(session):
    return session.execute(PREVIEW_METADATA)["paused"]


def assert_transport_holds(session, paused):
    deadline = time.monotonic() + TRANSPORT_HOLD_SECONDS
    while time.monotonic() < deadline:
        assert preview_paused(session) is paused
        time.sleep(POLL_SECONDS)


def shows_timeline_at(session, seconds):
    metadata = session.execute(PREVIEW_METADATA)
    position = metadata.get("timeline_position")
    return preview_title(session) == TIMELINE_PREVIEW_TITLE and position is not None and abs(position - seconds) <= FRAME_SECONDS


def shows_source_at(session, name, seconds):
    position = session.execute(PREVIEW_METADATA).get("position")
    return preview_title(session) == f"Preview: {name}" and position is not None and abs(position - seconds) <= FRAME_SECONDS


def untick_play_whole_timeline(window):
    window.click(PLAY_WHOLE_TIMELINE_BOX)
    wait_until(
        "the Play whole timeline box never unticked",
        lambda: window.session.property(PLAY_WHOLE_TIMELINE_BOX, "checked") is False,
        REACTION_TIMEOUT_SECONDS,
    )


def write_small_picture(path, seconds):
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"testsrc2=size={FOLLOWED_CLIP_SIZE}:rate={FIXTURE_FPS}:duration={seconds}",
        "-c:v", "ffv1",
        str(path),
    )
    return path


def test_ticking_and_unticking_play_whole_timeline_swaps_the_preview_at_the_playhead(window, tmp_path):
    session = window.session
    media = tmp_path / "media"
    media.mkdir()
    first = write_small_picture(media / "first.mov", SWAP_CLIP_SECONDS)
    second = write_small_picture(media / "second.mov", SWAP_CLIP_SECONDS)
    sound = write_sound(media / "timeline.wav", SWAP_TIMELINE_FRAMES / FIXTURE_FPS)
    whole_clip = ("00:00:00:00", f"00:00:{SWAP_CLIP_SECONDS:02d}:00")

    choose_in_dialog(window, "#import-video", first)
    choose_in_dialog(window, "#import-video", second)
    choose_in_dialog(window, "#import-audio", sound)
    wait_until(
        "the two clips never took their sources' lengths",
        lambda: session.execute(CLIP_TITLES)
        == [clip_title(first.name, *whole_clip), clip_title(second.name, *whole_clip)],
        IMPORT_TIMEOUT_SECONDS,
    )
    window.click(TIMELINE_CLIP.format(1))
    replace_field_text(window, TIMELINE_IN_FIELD, SWAP_SECOND_CLIP_IN)
    window.press(NEXT_FIELD_KEY)
    wait_until(
        "the second clip never took its in point",
        lambda: session.execute(CLIP_TITLES)[1] == clip_title(second.name, SWAP_SECOND_CLIP_IN, whole_clip[1]),
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.property(PLAY_WHOLE_TIMELINE_BOX, "checked") is False

    pick_asset(window, first.name)
    window.click("#btn-preview")
    wait_until(
        "Preview never showed the first clip's source",
        lambda: preview_title(session) == f"Preview: {first.name}" and reported_duration(session) > 0,
        PREVIEW_TIMEOUT_SECONDS,
    )
    session.execute(PREVIEW_PLAY_PAUSE)
    wait_until("the preview never paused", lambda: preview_paused(session) is True, REACTION_TIMEOUT_SECONDS)
    click_first_frame_of_clip(window, TIMELINE_CLIP.format(1), SWAP_CLIP_FRAMES - SWAP_SECOND_CLIP_IN_FRAME)
    wait_until(
        "a click on the second clip never showed its source at the in point",
        lambda: shows_source_at(session, second.name, SWAP_SECOND_CLIP_IN_FRAME / FIXTURE_FPS),
        PREVIEW_TIMEOUT_SECONDS,
    )
    session.execute(PREVIEW_SEEK, SWAP_SOURCE_SECONDS)
    wait_until(
        "the editor playhead never followed the second clip's source",
        lambda: editor_playhead_frame(session) == SWAP_PLAYHEAD_FRAME,
        REACTION_TIMEOUT_SECONDS,
    )

    tick_play_whole_timeline(window)
    wait_until(
        "ticking the box never swapped the clip's source for the timeline at the playhead",
        lambda: shows_timeline_at(session, SWAP_PLAYHEAD_FRAME / FIXTURE_FPS),
        PREVIEW_TIMEOUT_SECONDS,
    )
    wait_until(
        "the preview never reported the timeline's duration",
        lambda: reported_duration(session) == pytest.approx(SWAP_TIMELINE_FRAMES / FIXTURE_FPS),
        REACTION_TIMEOUT_SECONDS,
    )
    assert_transport_holds(session, paused=True)

    untick_play_whole_timeline(window)
    wait_until(
        "unticking the box never swapped the timeline for the second clip's source under the playhead",
        lambda: shows_source_at(session, second.name, SWAP_SOURCE_SECONDS),
        PREVIEW_TIMEOUT_SECONDS,
    )
    # the editor playhead follows the preview's position reports, which land after the load
    wait_until(
        "the editor playhead never came back to the second clip's source frame",
        lambda: editor_playhead_frame(session) == SWAP_PLAYHEAD_FRAME,
        REACTION_TIMEOUT_SECONDS,
    )
    assert_transport_holds(session, paused=True)

    session.execute(PREVIEW_PLAY_PAUSE)
    wait_until("the preview never played", lambda: preview_paused(session) is False, REACTION_TIMEOUT_SECONDS)
    tick_play_whole_timeline(window)
    wait_until(
        "ticking the box never swapped the playing source for the timeline",
        lambda: preview_title(session) == TIMELINE_PREVIEW_TITLE
        and session.execute(PREVIEW_METADATA).get("timeline_position") is not None,
        PREVIEW_TIMEOUT_SECONDS,
    )
    assert_transport_holds(session, paused=False)
    untick_play_whole_timeline(window)
    wait_until(
        "unticking the box never swapped the playing timeline for the second clip's source",
        lambda: preview_title(session) == f"Preview: {second.name}",
        PREVIEW_TIMEOUT_SECONDS,
    )
    assert_transport_holds(session, paused=False)


RENDER_STATUS_PREFIX = "Rendering layers:"
PREVIEW_FAILED_PREFIX = "Preview failed:"
RENDER_TIMEOUT_SECONDS = 300
RENDERED_BASE_SECONDS = 4
RENDERED_OVERLAY_START = "00:00:01:00"
RENDERED_OVERLAY_START_SECONDS = 1
RENDERED_STRETCHES_DIRECTORY = "cache/com.imfwizard.desktop/preview-timeline/timeline-stretches-g2g"


def preview_position(session):
    return session.execute(PREVIEW_METADATA)["position"]


def test_play_timeline_renders_a_clip_with_alpha_on_layer_1_and_plays_through_it(window, tmp_path):
    session = window.session
    media = tmp_path / "media"
    media.mkdir()
    base, _ = write_media(media, RENDERED_BASE_SECONDS)
    overlay = write_half_red_overlay(media / "titles.mov", OVERLAY_SECONDS)
    base_title = clip_title(base.name, "00:00:00:00", f"00:00:{RENDERED_BASE_SECONDS:02d}:00")
    overlay_title = clip_title(overlay.name, "00:00:00:00", f"00:00:{OVERLAY_SECONDS:02d}:00")

    choose_in_dialog(window, "#import-video", base)
    choose_in_dialog(window, "#import-video", overlay)
    wait_until(
        "the two clips never took their sources' lengths on layer 0",
        lambda: session.execute(CLIP_LAYERS) == [[base_title, 0], [overlay_title, 0]],
        IMPORT_TIMEOUT_SECONDS,
    )
    drag_clip_onto_row(window, TIMELINE_CLIP.format(1), LAYER_ROW.format(1))
    wait_until(
        "the dragged clip never moved onto layer 1",
        lambda: session.execute(CLIP_LAYERS) == [[overlay_title, 1], [base_title, 0]],
        REACTION_TIMEOUT_SECONDS,
    )
    window.click(TIMELINE_CLIP.format(1))
    wait_until(
        "a click never selected the clip on layer 1",
        lambda: session.property(SELECTED_CLIP_NAME, "textContent") == overlay.name,
        REACTION_TIMEOUT_SECONDS,
    )
    replace_field_text(window, TIMELINE_START_FIELD, RENDERED_OVERLAY_START)
    window.press(NEXT_FIELD_KEY)
    wait_until(
        "the clip on layer 1 never took its start",
        lambda: session.property(TIMELINE_START_FIELD, "value") == RENDERED_OVERLAY_START,
        REACTION_TIMEOUT_SECONDS,
    )

    tick_play_whole_timeline(window)
    window.click("#btn-preview")

    def rendered_and_loaded():
        status = status_text(session)
        if status.startswith(PREVIEW_FAILED_PREFIX):
            raise AssertionError(status)
        return reported_duration(session) > 0 and not status.startswith(RENDER_STATUS_PREFIX)

    wait_until("the layers never rendered and loaded", rendered_and_loaded, RENDER_TIMEOUT_SECONDS)
    assert reported_duration(session) == pytest.approx(RENDERED_BASE_SECONDS)
    rendered = list((tmp_path / RENDERED_STRETCHES_DIRECTORY).glob("*.mkv"))
    assert len(rendered) == 1, rendered
    stretch_start = RENDERED_OVERLAY_START_SECONDS
    stretch_end = RENDERED_OVERLAY_START_SECONDS + OVERLAY_SECONDS

    def inside_the_stretch():
        position = preview_position(session)
        return position is not None and stretch_start <= position < stretch_end

    def past_the_stretch():
        position = preview_position(session)
        return position is not None and position >= stretch_end

    wait_until(
        "the timeline never played into the rendered stretch",
        inside_the_stretch,
        PLAYHEAD_TIMEOUT_SECONDS,
    )
    wait_until(
        "the timeline never played past the rendered stretch",
        past_the_stretch,
        PLAYHEAD_TIMEOUT_SECONDS,
    )


MEASURE_MEDIA_SECONDS = 4
MEASURE_BUTTON = "#prop-measure-sound"
MEASURE_SOURCE = "#prop-loudness-source"
MEASURE_DELIVERED = "#prop-loudness-delivered"
MEASURE_STEPS = "#prop-loudness-steps"
SET_GAIN_BUTTON = "#prop-gain-to-target"
LOUDNESS_TARGET_FIELD = "#prop-loudness"
LOUDNESS_TARGET = "lufs=-20"
LOUDNESS_TARGET_LUFS = -20
TARGET_TOLERANCE_LU = 0.2
LOUDNESS_TOLERANCE_LU = 0.1
MEASURE_GAIN_FIELD = "#prop-audio-gain"
MEASURE_GAIN_TYPED = "-6"
MEASURE_GAIN_DB = -6
SOURCE_PREFIX = "Source: Integrated "
DELIVERED_PREFIX = "Delivered: Integrated "
UNCHANGED_SOURCE_STEPS = ["Source track as is"]
GAIN_STEP = "Applied gain/fades"
UNAPPLIED_TARGET_STEP = f"Loudness target {LOUDNESS_TARGET} not applied: the gain sets the level"
RIGHT_CHANNEL = 1
LOUDNESS_CHART_CURVE = "#prop-loudness-chart svg.loudness-chart path.loudness-chart-curve"
LOUDNESS_CURVE_CHOICES = 'return [...document.querySelectorAll("#prop-loudness-curves input")].map((box) => box.value);'
CHANNEL_CURVE_PATH = 'return document.querySelector(`#prop-loudness-chart path.loudness-chart-channel[data-channel="${arguments[0]}"]`)?.getAttribute("d") ?? null;'
AUDIO_MAP_ROW_NAMES = 'return [...document.querySelectorAll("#prop-audio-map tbody th")].map((th) => th.textContent);'
AUDIO_MAP_FIRST_ROW_LANES = 'return [...document.querySelectorAll("#prop-audio-map input[data-input=\\"1\\"]")].map((cell) => cell.dataset.lane);'
CHANNEL_PEAK_PATH = 'return document.querySelector(`#prop-loudness-chart path.loudness-chart-channel-peak[data-channel="${arguments[0]}"]`)?.getAttribute("d") ?? null;'
LOUDNESS_CHART = "#prop-loudness-chart svg.loudness-chart"
LOUDNESS_READOUT = "#prop-loudness-chart .loudness-chart-readout"
READOUT_TIME = re.compile(r"\d\d:\d\d\.\d: ")
RIGHT_PEAK_DBTP = -20
PROPERTIES_LEGENDS = 'return [...document.querySelectorAll("#properties fieldset > legend")].map((legend) => legend.textContent);'
SEVEN_ONE_LANES = ["L", "R", "C", "LFE", "Ls", "Rs", "Lrs", "Rrs"]


# L louder than R so each channel has a curve of its own
def write_stereo_sound(path, seconds):
    run_ffmpeg(
        "-f", "lavfi",
        "-i", f"aevalsrc=0.5*sin(2*PI*1000*t)|0.1*sin(2*PI*1000*t):s=48000:d={seconds}",
        "-c:a", "pcm_s24le",
        str(path),
    )
    return path


def integrated_lufs_after(session, css, prefix):
    return float(session.property(css, "textContent").removeprefix(prefix).split()[0])


# the source and delivered integrated loudness of one press of Measure
def measure_integrated_lufs(window, expected_steps):
    session = window.session
    window.click(MEASURE_BUTTON)
    wait_until(
        "the sound measurement never came back",
        lambda: session.property(MEASURE_SOURCE, "textContent").startswith(SOURCE_PREFIX)
        and session.property(MEASURE_DELIVERED, "textContent").startswith(DELIVERED_PREFIX),
        STATUS_TIMEOUT_SECONDS,
    )
    assert session.property(MEASURE_STEPS, "textContent").split(", ") == expected_steps
    curve = session.attribute(LOUDNESS_CHART_CURVE, "d")
    assert curve.startswith("M") and "L" in curve, curve
    return (
        integrated_lufs_after(session, MEASURE_SOURCE, SOURCE_PREFIX),
        integrated_lufs_after(session, MEASURE_DELIVERED, DELIVERED_PREFIX),
    )


def test_measure_shows_the_delivered_level_and_a_curve_per_ticked_channel(window, tmp_path):
    session = window.session
    legends = session.execute(PROPERTIES_LEGENDS)
    assert legends.index("Output") == legends.index("IMP") + 1, legends
    media = tmp_path / "media"
    media.mkdir()
    picture = write_picture(media / "picture.mov", MEASURE_MEDIA_SECONDS)
    sound = write_stereo_sound(media / "stereo.wav", MEASURE_MEDIA_SECONDS)

    choose_in_dialog(window, "#import-video", picture)
    choose_in_dialog(window, "#import-audio", sound)
    wait_until(
        "the channel map never drew a row for each channel",
        lambda: session.execute(AUDIO_MAP_ROW_NAMES) == ["Channel 1", "Channel 2"],
        IMPORT_TIMEOUT_SECONDS,
    )
    assert session.execute(AUDIO_MAP_FIRST_ROW_LANES) == SEVEN_ONE_LANES

    source, delivered = measure_integrated_lufs(window, UNCHANGED_SOURCE_STEPS)
    assert source == delivered
    assert session.execute(LOUDNESS_CURVE_CHOICES) == ["mix", "peaks", "L", "R"]
    assert session.execute(CHANNEL_CURVE_PATH, RIGHT_CHANNEL) is None
    window.click('#prop-loudness-curves input[value="R"]')
    wait_until(
        "ticking R never drew its curve",
        lambda: (session.execute(CHANNEL_CURVE_PATH, RIGHT_CHANNEL) or "").startswith("M"),
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.execute(CHANNEL_PEAK_PATH, RIGHT_CHANNEL) is None
    window.click('#prop-loudness-curves input[value="peaks"]')
    wait_until(
        "ticking Channel peaks never drew R's peaks",
        lambda: (session.execute(CHANNEL_PEAK_PATH, RIGHT_CHANNEL) or "").startswith("M"),
        REACTION_TIMEOUT_SECONDS,
    )
    window.point_at(LOUDNESS_CHART)
    wait_until(
        "pointing at the chart never showed the readout",
        lambda: session.text(LOUDNESS_READOUT),
        REACTION_TIMEOUT_SECONDS,
    )
    readout = session.text(LOUDNESS_READOUT)
    assert READOUT_TIME.match(readout), readout
    # the R tone is 0.1 of full scale, -20 dBTP
    assert f"R peak {RIGHT_PEAK_DBTP:.1f} dBTP" in readout, readout
    window.click(NEUTRAL_TARGET)

    window.click(MEASURE_GAIN_FIELD)
    window.type_text(MEASURE_GAIN_TYPED)
    window.click(NEUTRAL_TARGET)
    _, quieter = measure_integrated_lufs(window, [GAIN_STEP])
    assert (session.execute(CHANNEL_CURVE_PATH, RIGHT_CHANNEL) or "").startswith("M"), "the R tick was lost"
    assert abs(source + MEASURE_GAIN_DB - quieter) < LOUDNESS_TOLERANCE_LU, (source, quieter)

    window.click(LOUDNESS_TARGET_FIELD)
    window.type_text(LOUDNESS_TARGET)
    window.click(NEUTRAL_TARGET)
    wait_until(
        "Set gain to reach target stayed disabled",
        lambda: session.property(SET_GAIN_BUTTON, "disabled") is False,
        REACTION_TIMEOUT_SECONDS,
    )
    window.click(SET_GAIN_BUTTON)
    gain_db = float(session.property(MEASURE_GAIN_FIELD, "value"))
    _, on_target = measure_integrated_lufs(window, [UNAPPLIED_TARGET_STEP, GAIN_STEP])
    assert abs(on_target - LOUDNESS_TARGET_LUFS) < TARGET_TOLERANCE_LU, (gain_db, on_target)


NETFLIX_BITRATE_MBPS = 800
TYPED_BITRATE_MBPS = 300
DELIVERY_IMAGES = 12
DELIVERY_TITLE = "Delivery"
# Netflix carries a bitrate, Disney+ states none and keeps the one in Properties
DELIVERY_BITRATES = {"netflix": NETFLIX_BITRATE_MBPS, "disney": TYPED_BITRATE_MBPS}
QUEUED_TARGETS = """
return [...document.querySelectorAll('#view-deliver .checkbox-group input:checked')].map(box => box.value);
"""


def test_a_delivery_preset_sets_the_bitrate_and_batch_delivery_queues_a_build_per_target(window, tmp_path):
    session = window.session
    # webkit selects an option by its first letter while the closed select has focus
    window.click('label[for="prop-preset"]')
    window.type_text("n")
    wait_until(
        "picking Netflix never set the bitrate",
        lambda: session.property("#prop-bandwidth", "value") == str(NETFLIX_BITRATE_MBPS),
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.text("#prop-preset-bitrate") == f"Netflix App#2E sets Bitrate to {NETFLIX_BITRATE_MBPS} Mbps."

    window.click("#prop-bandwidth")
    window.press(SELECT_ALL_CHORD)
    window.type_text(str(TYPED_BITRATE_MBPS))
    assert session.property("#prop-preset", "value") == "custom"
    assert session.text("#prop-preset-bitrate") == ""

    sequence = write_image_sequence(tmp_path / "frames", DELIVERY_IMAGES)
    output = tmp_path / "deliveries"
    output.mkdir()
    window.press("ctrl+5")
    choose_in_dialog(window, "#del-browse-video", sequence)
    choose_in_dialog(window, "#del-browse-output", output)
    window.click("#del-title")
    window.type_text(DELIVERY_TITLE)
    window.click('#view-deliver input[value="disney"]')
    assert session.execute(QUEUED_TARGETS) == list(DELIVERY_BITRATES)

    window.click("#del-start")
    wait_until(
        "Start Delivery never reported the queued builds",
        lambda: session.text("#del-results").count("\n") == len(DELIVERY_BITRATES) - 1,
        REACTION_TIMEOUT_SECONDS,
    )
    assert session.text("#del-results").splitlines() == [
        f"✓ Queued {target} at {mbps} Mbps" for target, mbps in DELIVERY_BITRATES.items()
    ]
    jobs = stored_jobs(Path(window.environment["IMFWIZARD_GUI_JOBS_FILE"]))
    assert {job["config"]["title"]: job["config"]["bandwidth"] for job in jobs} == {
        f"{DELIVERY_TITLE} [{target}]": mbps for target, mbps in DELIVERY_BITRATES.items()
    }


TRANSCODE_TIMEOUT_SECONDS = 120


def video_codec(path):
    probed = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(probed.stdout)["streams"][0]["codec_name"]


def test_transcode_writes_the_named_file_with_the_picked_codec(window, tmp_path):
    session = window.session
    source = write_picture(tmp_path / "source.mov", BUILD_MEDIA_SECONDS)
    output = tmp_path / "transcoded.mov"
    window.press("ctrl+4")
    choose_in_dialog(window, "#tc-browse-input", source)
    windows_before = visible_windows()
    window.click("#tc-browse-output")
    window.answer_save_dialog(output, windows_before)
    window.click('label[for="tc-codec"]')
    window.type_text("p")
    assert session.property("#tc-codec", "value") == "prores_ks"

    window.click("#tc-start")
    wait_until(
        "Transcode never finished",
        lambda: session.text("#tc-results").startswith(("✓", "✗")),
        TRANSCODE_TIMEOUT_SECONDS,
    )
    assert session.text("#tc-results").startswith("✓ Done"), session.text("#tc-results")
    assert video_codec(output) == "prores"


EDITED_TITLE = "Edited Title"
EDITED_ISSUER = "Edited Issuer"
METADATA_SAVED = "✓ Metadata saved"


def imp_info(directory):
    shown = subprocess.run((str(cli_binary()), "info", str(directory)), capture_output=True, text=True, check=True)
    return json.loads(shown.stdout)


def test_save_metadata_retitles_the_imp_and_keeps_the_annotation(window, single_segment_imp, tmp_path):
    session = window.session
    package = tmp_path / "metadata"
    shutil.copytree(single_segment_imp.directory, package)
    before = imp_info(package)
    window.press("ctrl+3")
    choose_in_dialog(window, "#meta-browse", package)
    wait_until(
        "the metadata never loaded",
        lambda: session.property("#meta-title", "value") == before["title"],
        REACTION_TIMEOUT_SECONDS,
    )
    for field, text in (("#meta-title", EDITED_TITLE), ("#meta-issuer", EDITED_ISSUER)):
        window.click(field)
        window.press(SELECT_ALL_CHORD)
        window.type_text(text)

    window.click("#meta-save")
    wait_until(
        "Save Metadata never finished",
        lambda: status_text(session) == METADATA_SAVED or status_text(session).startswith("✗"),
        STATUS_TIMEOUT_SECONDS,
    )
    assert status_text(session) == METADATA_SAVED
    after = imp_info(package)
    assert (after["title"], after["annotation"], after["issuer"]) == (EDITED_TITLE, before["annotation"], EDITED_ISSUER)
