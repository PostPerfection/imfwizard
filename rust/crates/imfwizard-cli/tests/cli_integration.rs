use assert_cmd::Command;
use predicates::prelude::*;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use tempfile::TempDir;

fn cmd() -> Command {
    static CONFIG_DIRECTORY: OnceLock<TempDir> = OnceLock::new();
    let directory = CONFIG_DIRECTORY.get_or_init(|| TempDir::new().unwrap());
    let mut command = Command::cargo_bin("imfwizard").unwrap();
    command.env("XDG_CONFIG_HOME", directory.path());
    command
}

#[test]
fn version_flag() {
    cmd().arg("--version").assert().success().stdout(
        predicate::str::contains("imfwizard")
            .and(predicate::str::contains(env!("CARGO_PKG_VERSION"))),
    );
}

#[test]
fn help_flag() {
    cmd()
        .arg("--help")
        .assert()
        .success()
        .stdout(predicate::str::contains("Usage:"))
        .stdout(predicate::str::contains("create"))
        .stdout(predicate::str::contains("encode"))
        .stdout(predicate::str::contains("analytics"))
        .stdout(predicate::str::contains("profiles"))
        .stdout(predicate::str::contains("preferences"))
        .stdout(predicate::str::contains("--license"))
        .stdout(predicate::str::contains("--registration-url"));
}

#[test]
fn a_registration_url_requires_a_license() {
    let directory = TempDir::new().unwrap();
    cmd()
        .env("XDG_CONFIG_HOME", directory.path())
        .args([
            "--gpu",
            "--registration-url",
            "https://example.com/register",
            "profiles",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("--license"));
}

#[test]
fn the_gpu_preference_stays_on_the_cpu_when_no_plugin_loads() {
    let directory = TempDir::new().unwrap();
    let missing = directory.path().join("does_not_exist");
    cmd()
        .env("XDG_CONFIG_HOME", directory.path())
        .args(["preferences", "set", "gpu", "true"])
        .assert()
        .success();

    cmd()
        .env("XDG_CONFIG_HOME", directory.path())
        .env("GRK_NO_PLUGIN", "1")
        .args(["validate", missing.to_str().unwrap()])
        .assert()
        .failure()
        .stderr(predicate::str::contains("stays on the CPU"));

    cmd()
        .env("XDG_CONFIG_HOME", directory.path())
        .env("GRK_NO_PLUGIN", "1")
        .args(["--gpu", "validate", missing.to_str().unwrap()])
        .assert()
        .failure()
        .stderr(predicate::str::contains("did not initialise"))
        .stderr(predicate::str::contains("stays on the CPU").not());
}

#[test]
fn preferences_are_shared_between_invocations() {
    let directory = TempDir::new().unwrap();

    cmd()
        .env("XDG_CONFIG_HOME", directory.path())
        .args(["preferences", "set", "gpu-license", "test-license"])
        .assert()
        .success()
        .stdout(predicate::str::contains("\"gpuLicense\": \"test-license\""));

    cmd()
        .env("XDG_CONFIG_HOME", directory.path())
        .args(["preferences", "show"])
        .assert()
        .success()
        .stdout(predicate::str::contains("\"gpuLicense\": \"test-license\""))
        .stdout(predicate::str::contains("\"version\": 2"));
}

#[test]
fn create_subcommand_help() {
    cmd()
        .args(["create", "--help"])
        .assert()
        .success()
        .stdout(predicate::str::contains("Create"));
}

#[test]
fn encode_subcommand_help() {
    cmd()
        .args(["encode", "--help"])
        .assert()
        .success()
        .stdout(predicate::str::contains("Encode"));
}

#[test]
fn report_offers_the_finished_picture_scan() {
    cmd()
        .args(["report", "--help"])
        .assert()
        .success()
        .stdout(predicate::str::contains("--scan-picture"));
}

#[test]
fn profiles_lists_output() {
    cmd().args(["profiles"]).assert().success();
}

#[test]
fn validate_missing_directory() {
    let dir = TempDir::new().unwrap();
    let nonexistent = dir.path().join("does_not_exist");

    cmd()
        .args(["validate", nonexistent.to_str().unwrap()])
        .assert()
        .failure()
        .stderr(predicate::str::contains("Not a directory"));
}

#[test]
fn validate_empty_directory() {
    let dir = TempDir::new().unwrap();

    cmd()
        .args(["validate", dir.path().to_str().unwrap()])
        .assert()
        .failure()
        .stderr(predicate::str::contains("No Composition Playlist"));
}

#[test]
fn hash_missing_file() {
    cmd()
        .args(["hash", "/nonexistent/file.mxf"])
        .assert()
        .failure();
}

#[test]
fn hash_existing_file() {
    let dir = TempDir::new().unwrap();
    let file = dir.path().join("test.bin");
    std::fs::write(&file, b"hello world").unwrap();

    cmd()
        .args(["hash", file.to_str().unwrap()])
        .assert()
        .success();
}

#[test]
fn timecode_conversion() {
    cmd()
        .args(["timecode", "--help"])
        .assert()
        .success()
        .stdout(predicate::str::contains("timecode"));
}

#[test]
fn verbose_flag_accepted() {
    cmd().args(["-v", "profiles"]).assert().success();
}

#[test]
fn create_requires_input() {
    // create without arguments should fail
    cmd().args(["create"]).assert().failure();
}

/// Every source treatment flag has to reach `create`, since the GUI's Properties
/// panel offers a control for each and the two are meant to stay one tool.
#[test]
fn create_offers_every_source_treatment_flag() {
    let help = cmd().args(["create", "--help"]).assert().success();
    let mut assertion = help;
    for flag in [
        "--audio-delay",
        "--source-colourspace",
        "--trim-start",
        "--trim-end",
        "--still-length",
        "--burn-subtitle",
        "--burn-subtitle-font",
    ] {
        assertion = assertion.stdout(predicate::str::contains(flag));
    }
}

/// A negative delay is a value, not an unknown flag. Proven by making the delay
/// itself the thing that fails: a one second WAV cannot absorb five seconds.
#[test]
fn a_negative_audio_delay_reaches_the_delay() {
    let dir = TempDir::new().unwrap();
    let wav = dir.path().join("sound.wav");
    write_sine_wav(&wav, 0.5);
    cmd()
        .args([
            "create",
            "-o",
            &dir.path().to_string_lossy(),
            "-t",
            "T",
            "--audio",
            &wav.to_string_lossy(),
            "--audio-delay",
            "-5000",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("audio delay of -5000 ms"));
}

/// An App 2E picture carries Rec.709 RGB, and no matrix reaches it from a DCI
/// X'Y'Z' source or from P3 with the DCI white, so both are refused by name
/// before anything is encoded.
#[test]
fn a_source_colourspace_with_no_route_to_rec709_is_refused_by_name() {
    let dir = TempDir::new().unwrap();
    let frames = dir.path().join("j2k");
    std::fs::create_dir_all(&frames).unwrap();
    std::fs::write(frames.join("frame_00000000.j2c"), b"codestream").unwrap();

    for (space, needle) in [("xyz", "X'Y'Z'"), ("p3", "p3d65")] {
        cmd()
            .args([
                "create",
                "-o",
                &dir.path().join("out").to_string_lossy(),
                "-t",
                "T",
                "--video",
                &frames.to_string_lossy(),
                "--source-colourspace",
                space,
            ])
            .assert()
            .failure()
            .stderr(predicate::str::contains(needle));
    }
}

#[test]
fn an_unknown_source_colourspace_is_refused_by_name() {
    let dir = TempDir::new().unwrap();
    cmd()
        .args([
            "create",
            "-o",
            &dir.path().to_string_lossy(),
            "-t",
            "Test",
            "--source-colourspace",
            "rec601",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("rec601"));
}

/// ACES and ACEScg are scene-referred, so the refusal has to say a render is
/// needed and name the flag that takes one.
#[test]
fn a_scene_referred_colourspace_is_refused_naming_the_render_it_needs() {
    let dir = TempDir::new().unwrap();
    for space in ["aces", "acescg"] {
        cmd()
            .args([
                "create",
                "-o",
                &dir.path().to_string_lossy(),
                "-t",
                "Test",
                "--source-colourspace",
                space,
            ])
            .assert()
            .failure()
            .stderr(predicate::str::contains("rendering transform"))
            .stderr(predicate::str::contains("--source-lut"));
    }
}

/// The LUT output is taken as already converted, so naming a source colour space
/// alongside it asks for two transforms.
#[test]
fn a_source_lut_and_a_source_colourspace_together_are_refused() {
    let dir = TempDir::new().unwrap();
    let lut = dir.path().join("identity.cube");
    std::fs::write(&lut, IDENTITY_CUBE).unwrap();

    cmd()
        .args([
            "create",
            "-o",
            &dir.path().join("out").to_string_lossy(),
            "-t",
            "Test",
            "--source-lut",
            &lut.to_string_lossy(),
            "--source-colourspace",
            "p3",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("cannot be used with"));
}

/// The LUT's output is the Rec.709 RGB the descriptor declares, so the plan
/// passes and the LUT reaches the decode.
#[test]
fn a_source_lut_passes_the_pre_build_check() {
    let dir = TempDir::new().unwrap();
    let lut = dir.path().join("to_rec709.cube");
    std::fs::write(&lut, IDENTITY_CUBE).unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_solid_clip(&clip, "red", 2, "24");

    cmd()
        .args([
            "create",
            "-o",
            &dir.path().join("out").to_string_lossy(),
            "-t",
            "Test",
            "--video",
            &clip.to_string_lossy(),
            "--source-lut",
            &lut.to_string_lossy(),
            "--check",
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("Pre-build check passed"));
}

#[test]
fn the_sound_of_the_video_without_a_language_raises_the_language_hint() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let check = |language: &[&str]| {
        let run = cmd()
            .args([
                "create",
                "--check",
                "-o",
                &dir.path().join("out").to_string_lossy(),
                "-t",
                "Spoken",
                "--video",
                &clip.to_string_lossy(),
            ])
            .args(language)
            .output()
            .unwrap();
        assert!(run.status.success(), "{run:?}");
        format!(
            "{}{}",
            String::from_utf8_lossy(&run.stdout),
            String::from_utf8_lossy(&run.stderr)
        )
    };

    assert!(check(&[]).contains("no language set"));
    assert!(!check(&["--audio-lang", "en"]).contains("no language set"));
}

/// A held still is encoded without a decode for the LUT to run in, so the pair
/// is refused rather than dropping the LUT.
#[test]
fn a_source_lut_on_a_held_still_is_refused() {
    let dir = TempDir::new().unwrap();
    let lut = dir.path().join("to_rec709.cube");
    std::fs::write(&lut, IDENTITY_CUBE).unwrap();
    let image = dir.path().join("slate.tif");
    std::fs::write(&image, b"not really a tiff").unwrap();

    cmd()
        .args([
            "create",
            "-o",
            &dir.path().join("out").to_string_lossy(),
            "-t",
            "Test",
            "--video",
            &image.to_string_lossy(),
            "--still-length",
            "2f",
            "--source-lut",
            &lut.to_string_lossy(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("to_rec709.cube").and(predicate::str::contains("still")));
}

/// The smallest legal .cube: a 2x2x2 grid whose entries are the cube corners, so
/// lut3d maps every value onto itself.
const IDENTITY_CUBE: &str = "LUT_3D_SIZE 2\n\
    0.0 0.0 0.0\n1.0 0.0 0.0\n0.0 1.0 0.0\n1.0 1.0 0.0\n\
    0.0 0.0 1.0\n1.0 0.0 1.0\n0.0 1.0 1.0\n1.0 1.0 1.0\n";

/// --hdr says nothing transformed the essence, and an App 2E encode transforms
/// nothing, so the two compose: the only thing left to refuse is the picture
/// that was never named.
#[test]
fn hdr_composes_with_the_only_source_colourspace_that_encodes() {
    let dir = TempDir::new().unwrap();
    let create = |extra: &[&str]| {
        let mut command = cmd();
        command.args([
            "create",
            "-o",
            &dir.path().to_string_lossy(),
            "-t",
            "Test",
            "--hdr",
            "pq-bt2020",
        ]);
        command.args(extra);
        command.assert().failure()
    };
    for extra in [&[][..], &["--source-colourspace", "rec709"][..]] {
        create(extra).stderr(
            predicate::str::contains("J2K input directory is required")
                .and(predicate::str::contains("--source-colourspace").not()),
        );
    }
    // xyz is a DCP picture whatever the HDR label says
    create(&["--source-colourspace", "xyz"]).stderr(predicate::str::contains("X'Y'Z'"));
    // a conversion lands on Rec.709 SDR, which the PQ descriptor contradicts
    create(&["--source-colourspace", "p3d65"]).stderr(
        predicate::str::contains("--source-colourspace P3D65")
            .and(predicate::str::contains("Rec.709 SDR")),
    );
}

#[test]
fn a_bad_duration_spec_names_both_forms() {
    let dir = TempDir::new().unwrap();
    for flag in ["--trim-start", "--trim-end", "--still-length"] {
        cmd()
            .args([
                "create",
                "-o",
                &dir.path().to_string_lossy(),
                "-t",
                "Test",
                flag,
                "48",
            ])
            .assert()
            .failure()
            .stderr(predicate::str::contains("48f").and(predicate::str::contains("2s")));
    }
}

#[test]
fn a_still_length_without_a_still_input_is_refused() {
    let dir = TempDir::new().unwrap();
    let movie = dir.path().join("clip.mov");
    std::fs::write(&movie, b"not really a movie").unwrap();
    cmd()
        .args([
            "create",
            "-o",
            &dir.path().to_string_lossy(),
            "-t",
            "Test",
            "--video",
            &movie.to_string_lossy(),
            "--still-length",
            "2s",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("--still-length"));
}

#[test]
fn a_still_input_without_a_still_length_is_refused() {
    let dir = TempDir::new().unwrap();
    let image = dir.path().join("slate.tif");
    std::fs::write(&image, b"not really a tiff").unwrap();
    cmd()
        .args([
            "create",
            "-o",
            &dir.path().to_string_lossy(),
            "-t",
            "Test",
            "--video",
            &image.to_string_lossy(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("single image"));
}

#[test]
fn transcode_subcommand_help() {
    cmd()
        .args(["transcode", "--help"])
        .assert()
        .success()
        .stdout(predicate::str::contains("Transcode"));
}

#[test]
fn subtitle_convert_help() {
    cmd()
        .args(["subtitle-convert", "--help"])
        .assert()
        .success();
}

/// A one second colour-bars clip with a sine tone, at the raster asked for.
fn synthesize_clip(path: &Path, width: u32, height: u32) {
    let output = std::process::Command::new("ffmpeg")
        .args([
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            &format!("testsrc=s={width}x{height}:d=1:r=24"),
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:duration=1",
            "-frames:v",
            "24",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s24le",
            "-ar",
            "48000",
        ])
        .arg(path)
        .output()
        .expect("ffmpeg");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

/// A finished IMP holds the package and nothing else: the codestreams and the
/// demuxed sound the build wrote are scratch, and they used to ship inside it.
#[test]
fn a_finished_imp_holds_none_of_the_build_scratch() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Scratch",
            "--video",
            &clip.to_string_lossy(),
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    assert!(
        !output.join("j2k").exists(),
        "the codestreams shipped inside the package"
    );
    assert!(
        !output.join("audio_demux.wav").exists(),
        "the demuxed sound shipped inside the package"
    );
    let package: Vec<_> = std::fs::read_dir(&output)
        .unwrap()
        .filter_map(|e| Some(e.ok()?.file_name().to_string_lossy().into_owned()))
        .collect();
    assert!(package.iter().any(|n| n == "ASSETMAP.xml"), "{package:?}");
    assert!(package.iter().any(|n| n.starts_with("CPL_")), "{package:?}");
    assert!(
        package.iter().any(|n| n.starts_with("VIDEO_")),
        "{package:?}"
    );

    cmd()
        .args(["validate", &output.to_string_lossy()])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP validation PASSED"));
}

/// A build that fails after the encode keeps every frame it compressed, so the
/// codestreams are still there to look at or to package by hand.
#[test]
fn a_failed_build_keeps_the_codestreams() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Kept",
            "--video",
            &clip.to_string_lossy(),
            "--audio-map",
            "9:L",
        ])
        .assert()
        .failure();

    let codestreams = std::fs::read_dir(output.join("j2k"))
        .expect("the codestreams a failed build encoded")
        .filter(|entry| {
            entry
                .as_ref()
                .is_ok_and(|e| e.path().extension().is_some_and(|x| x == "j2c"))
        })
        .count();
    assert_eq!(codestreams, 24, "one codestream per source frame");
}

/// The headline feature: a video source has to come out the far end as a package.
/// This is the only test that runs a real J2K encode, and it is the one that
/// would have caught `create` shipping without the postkit `grok-ffi` feature,
/// which made every video encode fail on the first frame.
#[test]
fn a_video_source_encodes_and_packages() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--keep-intermediates",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Encode Smoke",
            "--video",
            &clip.to_string_lossy(),
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    let codestreams = std::fs::read_dir(output.join("j2k"))
        .expect("j2k output directory")
        .filter(|entry| {
            entry
                .as_ref()
                .is_ok_and(|e| e.path().extension().is_some_and(|x| x == "j2c"))
        })
        .count();
    assert_eq!(codestreams, 24, "one codestream per source frame");

    let package: Vec<_> = std::fs::read_dir(&output)
        .unwrap()
        .filter_map(|e| Some(e.ok()?.file_name().to_string_lossy().into_owned()))
        .collect();
    assert!(package.iter().any(|n| n == "ASSETMAP.xml"), "{package:?}");
    assert!(package.iter().any(|n| n.starts_with("CPL_")), "{package:?}");
    assert!(
        package.iter().any(|n| n.starts_with("VIDEO_")),
        "{package:?}"
    );
}

/// A fractional rate has to reach the decoder as itself. At `fps=24` a 23.976
/// source gains a frame every 42 seconds, so 500 frames come out as 501 and the
/// composition runs long against a CPL that says 24000/1001.
#[test]
fn a_23_976_source_encodes_one_codestream_per_source_frame() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    let made = std::process::Command::new("ffmpeg")
        .args([
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=1920x1080:r=24000/1001",
            "-frames:v",
            "500",
            "-pix_fmt",
            "yuv420p",
        ])
        .arg(&clip)
        .output()
        .expect("ffmpeg");
    assert!(
        made.status.success(),
        "{}",
        String::from_utf8_lossy(&made.stderr)
    );
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--keep-intermediates",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Fractional Rate",
            "--video",
            &clip.to_string_lossy(),
            "--fps-num",
            "24000",
            "--fps-den",
            "1001",
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    let codestreams = std::fs::read_dir(output.join("j2k"))
        .expect("j2k output directory")
        .filter(|entry| {
            entry
                .as_ref()
                .is_ok_and(|e| e.path().extension().is_some_and(|x| x == "j2c"))
        })
        .count();
    assert_eq!(
        codestreams, 500,
        "a 23.976 source decoded at 24 fps would gain a frame"
    );
}

const PAL_RATE: &str = "25";
const PAL_CLIP_FRAMES: u32 = 4;

fn package_file(imp: &Path, prefix: &str) -> PathBuf {
    std::fs::read_dir(imp)
        .unwrap()
        .filter_map(|entry| entry.ok().map(|entry| entry.path()))
        .find(|path| {
            path.file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.starts_with(prefix))
        })
        .unwrap_or_else(|| panic!("the package has no {prefix} file"))
}

/// A video plays at its own rate, so with no rate named the package has to
/// declare that one rather than 24.
#[test]
fn a_25_fps_source_with_no_rate_named_packages_at_25() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("pal.mov");
    synthesize_solid_clip(&clip, "red", PAL_CLIP_FRAMES, PAL_RATE);
    let imp = create_imp(dir.path(), "pal", &clip, &[]);

    let cpl = std::fs::read_to_string(package_file(&imp, "CPL_")).unwrap();
    assert!(cpl.contains("<EditRate>25 1</EditRate>"), "{cpl}");
    let mut reader = asdcplib::as02::jp2k::MxfReader::new();
    reader
        .open_read(&package_file(&imp, "VIDEO_").to_string_lossy())
        .expect("the picture MXF opens");
    let descriptor = reader.picture_descriptor().expect("a picture descriptor");
    assert_eq!(descriptor.edit_rate, asdcplib::Rational::new(25, 1));
    assert_eq!(descriptor.container_duration, PAL_CLIP_FRAMES);
}

/// A named rate the video does not play at would declare the picture at the
/// wrong speed, so it is refused before any frame is encoded.
#[test]
fn a_named_rate_the_video_does_not_play_at_is_refused_before_the_encode() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("pal.mov");
    synthesize_solid_clip(&clip, "red", PAL_CLIP_FRAMES, PAL_RATE);
    let output = dir.path().join("imp");

    for check in [&["--check"][..], &[]] {
        cmd()
            .args([
                "create",
                "-o",
                &output.to_string_lossy(),
                "-t",
                "Mismatched",
                "--video",
                &clip.to_string_lossy(),
                "--fps-num",
                "24",
            ])
            .args(check)
            .assert()
            .failure()
            .stderr(predicate::str::contains(
                "plays at 25/1 fps, but the edit rate asked for is 24/1",
            ));
        assert!(!output.exists(), "nothing may be written or encoded");
    }
}

/// `create` classifies its picture the way the GUI does, so a directory of
/// stills encodes through postkit instead of reaching the MXF wrapper as
/// codestreams it cannot read.
#[test]
fn an_image_sequence_directory_encodes_and_packages() {
    // tiff frames are read by postkit itself
    for (extension, pixel_format) in [("tif", "rgb24"), ("jpg", "yuvj420p")] {
        let dir = TempDir::new().unwrap();
        let frames = dir.path().join("frames");
        std::fs::create_dir_all(&frames).unwrap();
        let made = std::process::Command::new("ffmpeg")
            .args([
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=s=1920x1080:r=24",
                "-frames:v",
                "3",
                // the tiff encoder writes 8 or 16 bits a component and App 2E takes
                // 8, 10 or 12
                "-pix_fmt",
                pixel_format,
            ])
            .arg(frames.join(format!("frame_%06d.{extension}")))
            .output()
            .expect("ffmpeg");
        assert!(
            made.status.success(),
            "{}",
            String::from_utf8_lossy(&made.stderr)
        );
        let output = dir.path().join("imp");

        cmd()
            .args([
                "create",
                "--keep-intermediates",
                "-o",
                &output.to_string_lossy(),
                "-t",
                "Sequence Smoke",
                "--video",
                &frames.to_string_lossy(),
            ])
            .assert()
            .success()
            .stdout(predicate::str::contains("IMP created"));

        // the image-sequence encoder names its codestreams .j2k where the video one
        // names them .j2c
        let codestreams = std::fs::read_dir(output.join("j2k"))
            .expect("j2k output directory")
            .filter(|entry| {
                entry.as_ref().is_ok_and(|e| {
                    e.path()
                        .extension()
                        .is_some_and(|x| x == "j2c" || x == "j2k")
                })
            })
            .count();
        assert_eq!(
            codestreams, 3,
            "{extension}: one codestream per source frame"
        );

        let package: Vec<_> = std::fs::read_dir(&output)
            .unwrap()
            .filter_map(|e| Some(e.ok()?.file_name().to_string_lossy().into_owned()))
            .collect();
        assert!(
            package.iter().any(|n| n == "ASSETMAP.xml"),
            "{extension}: {package:?}"
        );
        assert!(
            package.iter().any(|n| n.starts_with("CPL_")),
            "{extension}: {package:?}"
        );
        assert!(
            package.iter().any(|n| n.starts_with("VIDEO_")),
            "{extension}: {package:?}"
        );
    }
}

/// A burn draws display-RGB text onto decoded frames, so every route that hands
/// the encoder X'Y'Z' or nothing to draw on has to be refused before an encode
/// starts.
#[test]
fn a_burn_subtitle_is_refused_wherever_it_would_be_drawn_in_the_wrong_place() {
    let dir = TempDir::new().unwrap();
    let srt = dir.path().join("cues.srt");
    std::fs::write(&srt, "1\n00:00:00,000 --> 00:00:02,000\nhello\n\n").unwrap();
    let clip = dir.path().join("clip.mov");
    std::fs::write(&clip, b"not really a movie").unwrap();
    let codestreams = dir.path().join("j2k");
    std::fs::create_dir_all(&codestreams).unwrap();
    std::fs::write(codestreams.join("frame_00000000.j2c"), b"codestream").unwrap();

    let create = |source: &Path, extra: &[&str]| {
        let mut command = cmd();
        command.args([
            "create",
            "-o",
            &dir.path().join("out").to_string_lossy(),
            "-t",
            "Burn",
            "--video",
            &source.to_string_lossy(),
            "--burn-subtitle",
            &srt.to_string_lossy(),
        ]);
        command.args(extra);
        command
    };

    for (mut command, needle) in [
        (create(&codestreams, &[]), "already compressed"),
        (
            create(&clip, &["--subtitle", &srt.to_string_lossy()]),
            "pick one",
        ),
    ] {
        command
            .assert()
            .failure()
            .stderr(predicate::str::contains(needle));
    }
}

/// The burn has to reach the encoder, not just pass the pre-encode checks: the
/// same clip encoded with and without cues must not come out the same picture.
#[test]
fn a_burnt_subtitle_changes_the_encoded_picture() {
    let dir = TempDir::new().unwrap();
    let srt = dir.path().join("cues.srt");
    std::fs::write(&srt, "1\n00:00:00,000 --> 00:00:01,000\nburnt in\n\n").unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);

    let first_codestream = |name: &str, burn: bool| -> Vec<u8> {
        let out = dir.path().join(name);
        let mut command = cmd();
        command.args([
            "create",
            "--keep-intermediates",
            "-o",
            &out.to_string_lossy(),
            "-t",
            name,
            "--video",
            &clip.to_string_lossy(),
        ]);
        if burn {
            command.args(["--burn-subtitle", &srt.to_string_lossy()]);
        }
        command.assert().success();
        let mut frames: Vec<PathBuf> = std::fs::read_dir(out.join("j2k"))
            .expect("j2k output directory")
            .filter_map(|entry| entry.ok().map(|e| e.path()))
            .filter(|path| path.extension().is_some_and(|x| x == "j2c"))
            .collect();
        frames.sort();
        std::fs::read(frames.first().expect("a codestream")).unwrap()
    };

    assert_ne!(
        first_codestream("plain", false),
        first_codestream("burnt", true),
        "the burn never reached the encoder"
    );
}

/// A held still is the input shape with no decoder of its own, so this is the
/// one that proves the burn is not tied to the video path. The hold costs one
/// encode per run of frames sharing a cue set, not one per frame.
#[test]
fn a_burnt_still_holds_one_codestream_per_cue_change_and_packages() {
    let dir = TempDir::new().unwrap();
    let card = dir.path().join("card.png");
    let made = std::process::Command::new("ffmpeg")
        .args([
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=gray:s=1920x1080",
            "-frames:v",
            "1",
        ])
        .arg(&card)
        .output()
        .expect("ffmpeg");
    assert!(
        made.status.success(),
        "{}",
        String::from_utf8_lossy(&made.stderr)
    );

    let srt = dir.path().join("cues.srt");
    std::fs::write(
        &srt,
        "1\n00:00:00,000 --> 00:00:01,000\nfirst line\n\n\
         2\n00:00:02,000 --> 00:00:03,000\nsecond line\n\n",
    )
    .unwrap();

    let output = dir.path().join("imp");
    cmd()
        .args([
            "create",
            "--keep-intermediates",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Burnt Still",
            "--video",
            &card.to_string_lossy(),
            "--still-length",
            "3s",
            "--burn-subtitle",
            &srt.to_string_lossy(),
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    // 3 seconds of hold over cues at 0-1s and 2-3s: the picture changes at
    // frames 24, 48 and 72, so four distinct frames are encoded.
    let held = output.join(postkit::still::HELD_PICTURE_DIR);
    let frame = |index: u64| std::fs::read(held.join(format!("frame_{index:08}.j2c"))).unwrap();
    assert_eq!(
        (0..72u64)
            .filter(|i| held.join(format!("frame_{i:08}.j2c")).exists())
            .count(),
        72,
        "every frame of the hold needs a file"
    );
    assert_eq!(frame(0), frame(12), "frames under one cue must be the same");
    assert_ne!(
        frame(0),
        frame(24),
        "the frame where the first cue ends must be a different picture"
    );
    assert_ne!(
        frame(24),
        frame(48),
        "the frame where the second cue starts must be a different picture"
    );

    let package: Vec<_> = std::fs::read_dir(&output)
        .unwrap()
        .filter_map(|e| Some(e.ok()?.file_name().to_string_lossy().into_owned()))
        .collect();
    assert!(package.iter().any(|n| n == "ASSETMAP.xml"), "{package:?}");
    assert!(package.iter().any(|n| n.starts_with("CPL_")), "{package:?}");
}

/// The wrapper refuses an illegal raster, but only once the encode has already
/// run. `create` has to refuse the same source up front, before it spends a pass
/// on essence nothing can wrap.
#[test]
fn an_illegal_raster_is_refused_before_any_encode() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    // the raster off a Sintel master, which App 2E has no place for
    synthesize_clip(&clip, 2048, 872);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Illegal Raster",
            "--video",
            &clip.to_string_lossy(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("2048x872").and(predicate::str::contains("--raster")));

    assert!(
        !output.join("j2k").exists(),
        "nothing should be encoded before the raster is checked"
    );
}

// write a mono 16-bit 48k WAV of a 1 kHz sine at the given peak amplitude (0..1)
fn write_sine_wav(path: &std::path::Path, amplitude: f64) {
    let sample_rate = 48_000u32;
    let samples: Vec<i16> = (0..sample_rate)
        .map(|n| {
            let t = n as f64 / sample_rate as f64;
            let v = amplitude * (2.0 * std::f64::consts::PI * 1000.0 * t).sin();
            (v * i16::MAX as f64).round() as i16
        })
        .collect();
    let data_bytes = samples.len() * 2;
    let mut buf = Vec::with_capacity(44 + data_bytes);
    buf.extend_from_slice(b"RIFF");
    buf.extend_from_slice(&((36 + data_bytes) as u32).to_le_bytes());
    buf.extend_from_slice(b"WAVE");
    buf.extend_from_slice(b"fmt ");
    buf.extend_from_slice(&16u32.to_le_bytes());
    buf.extend_from_slice(&1u16.to_le_bytes()); // PCM
    buf.extend_from_slice(&1u16.to_le_bytes()); // mono
    buf.extend_from_slice(&sample_rate.to_le_bytes());
    buf.extend_from_slice(&(sample_rate * 2).to_le_bytes()); // byte rate
    buf.extend_from_slice(&2u16.to_le_bytes()); // block align
    buf.extend_from_slice(&16u16.to_le_bytes()); // bits
    buf.extend_from_slice(b"data");
    buf.extend_from_slice(&(data_bytes as u32).to_le_bytes());
    for s in samples {
        buf.extend_from_slice(&s.to_le_bytes());
    }
    std::fs::write(path, buf).unwrap();
}

#[test]
fn loudness_adjust_to_target_writes_output() {
    let dir = TempDir::new().unwrap();
    let input = dir.path().join("in.wav");
    let output = dir.path().join("out.wav");
    write_sine_wav(&input, 0.25);
    cmd()
        .args([
            "loudness",
            input.to_str().unwrap(),
            "--adjust-to",
            "-24",
            "-o",
            output.to_str().unwrap(),
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("Gain applied"))
        .stdout(predicate::str::contains("Adjusted audio written"));
    assert!(output.exists(), "adjusted wav should exist");
}

#[test]
fn loudness_adjust_refuses_when_true_peak_would_clip() {
    let dir = TempDir::new().unwrap();
    let input = dir.path().join("quiet.wav");
    let output = dir.path().join("loud.wav");
    // quiet source + loud target forces a large positive gain that breaches the ceiling
    write_sine_wav(&input, 0.05);
    cmd()
        .args([
            "loudness",
            input.to_str().unwrap(),
            "--adjust-to",
            "-3",
            "-o",
            output.to_str().unwrap(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("true-peak ceiling exceeded"));
    assert!(!output.exists(), "clip-safe: nothing written on breach");
}

/// Every picture and audio-map flag has to reach `create`, since the GUI's
/// Properties panel offers a control for each and the two are one tool.
#[test]
fn create_offers_every_picture_and_audio_map_flag() {
    let help = cmd().args(["create", "--help"]).assert().success();
    let mut assertion = help;
    for flag in [
        "--crop-left",
        "--crop-right",
        "--crop-top",
        "--crop-bottom",
        "--auto-crop",
        "--auto-crop-threshold",
        "--fill-crop",
        "--deinterlace",
        "--denoise",
        "--rotate",
        "--flip",
        "--raster",
        "--audio-map",
    ] {
        assertion = assertion.stdout(predicate::str::contains(flag));
    }
}

/// The picture flags are refused before anything is encoded, since each of them
/// would otherwise be dropped without a word.
#[test]
fn the_picture_flags_are_refused_where_they_cannot_act() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    std::fs::write(&clip, b"not really a movie").unwrap();
    let codestreams = dir.path().join("j2k");
    std::fs::create_dir_all(&codestreams).unwrap();
    std::fs::write(codestreams.join("frame_00000000.j2c"), b"codestream").unwrap();

    let create = |source: &Path, extra: &[&str]| {
        let mut command = cmd();
        command.args([
            "create",
            "-o",
            &dir.path().join("out").to_string_lossy(),
            "-t",
            "Picture",
            "--video",
            &source.to_string_lossy(),
        ]);
        command.args(extra);
        command
    };

    for (mut command, needle) in [
        (create(&codestreams, &["--deinterlace"]), "already J2K"),
        (create(&clip, &["--raster", "1998x1080"]), "1998x1080"),
        (create(&clip, &["--rotate", "45"]), "45"),
        (create(&clip, &["--flip", "sideways"]), "sideways"),
        (
            create(&clip, &["--auto-crop-threshold", "0.2"]),
            "requires --auto-crop",
        ),
        (
            create(&clip, &["--fill-crop", "--crop-left", "10"]),
            "only one of them",
        ),
        (
            create(&clip, &["--fill-crop", "--auto-crop"]),
            "only one of them",
        ),
    ] {
        command
            .assert()
            .failure()
            .stderr(predicate::str::contains(needle));
    }
}

/// The track demuxed from `--video` is written before the map runs, so a map
/// with no `--audio` has to reach the demuxed sound.
#[test]
fn an_audio_map_reaches_the_track_demuxed_from_the_video() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--keep-intermediates",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Demuxed Map",
            "--video",
            &clip.to_string_lossy(),
            "--audio-map",
            "1:L,1:R,1:C@-6",
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    let mapped = output.join("audio_mapped.wav");
    let mut reader = hound::WavReader::open(&mapped).expect("the mapped wav");
    assert_eq!(reader.spec().channels, 3);
    let samples: Vec<i32> = reader.samples::<i32>().map(|s| s.unwrap()).collect();
    let half = 10f64.powf(-6.0 / 20.0);
    let mut sounding_frames = 0;
    for frame in 0..samples.len() / 3 {
        let left = samples[frame * 3] as f64;
        let centre = samples[frame * 3 + 2] as f64;
        assert!(
            (centre - left * half).abs() <= 1.0,
            "frame {frame}: centre {centre} is not {half} of {left}"
        );
        if left.abs() > 1000.0 {
            sounding_frames += 1;
        }
    }
    assert!(
        sounding_frames > 0,
        "the mapped lanes are silent, so the demuxed sine never reached the map"
    );
}

/// With no `--audio` and a video that carries no sound, the map has nothing to
/// apply to, which used to package silently.
#[test]
fn an_audio_map_on_a_video_with_no_sound_is_refused_by_name() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("silent.mov");
    synthesize_silent_clip(&clip);

    cmd()
        .args([
            "create",
            "-o",
            &dir.path().join("imp").to_string_lossy(),
            "-t",
            "Silent Map",
            "--video",
            &clip.to_string_lossy(),
            "--audio-map",
            "1:L,2:R",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains(
            "--audio-map has nothing to apply to",
        ))
        .stderr(predicate::str::contains("carries no audio stream"));
}

/// A three frame colour-bars clip with no audio stream at all.
fn synthesize_silent_clip(path: &Path) {
    let output = std::process::Command::new("ffmpeg")
        .args([
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=1920x1080:r=24",
            "-frames:v",
            "3",
            "-pix_fmt",
            "yuv420p",
            "-an",
        ])
        .arg(path)
        .output()
        .expect("ffmpeg");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn an_unreadable_audio_map_is_refused_by_name() {
    let dir = TempDir::new().unwrap();
    let wav = dir.path().join("sound.wav");
    write_sine_wav(&wav, 0.5);
    for (spec, needle) in [("1:Middle", "Middle"), ("banana", "not IN:OUT")] {
        cmd()
            .args([
                "create",
                "-o",
                &dir.path().join("out").to_string_lossy(),
                "-t",
                "Map",
                "--audio",
                &wav.to_string_lossy(),
                "--audio-map",
                spec,
            ])
            .assert()
            .failure()
            .stderr(predicate::str::contains(needle));
    }
}

/// The picture plan has to reach the encoder, not just the log: a turned source
/// fitted into a named raster comes out on that raster, not the source's own.
#[test]
fn a_rotated_source_encodes_onto_the_named_raster() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 2048, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--keep-intermediates",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Rotated",
            "--video",
            &clip.to_string_lossy(),
            "--rotate",
            "90",
            "--raster",
            "1920x1080",
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    let mut frames: Vec<PathBuf> = std::fs::read_dir(output.join("j2k"))
        .expect("j2k output directory")
        .filter_map(|entry| entry.ok().map(|e| e.path()))
        .filter(|path| path.extension().is_some_and(|x| x == "j2c"))
        .collect();
    frames.sort();
    let codestream = std::fs::read(frames.first().expect("a codestream")).unwrap();
    let header = postkit::j2k::parse_j2k_header(&codestream).expect("a J2K header");
    assert_eq!(
        (header.width, header.height),
        (1920, 1080),
        "the encode landed on {}x{}",
        header.width,
        header.height
    );
}

/// A stereo ramp mapped to L/R plus a -6 dB centre: the centre lane has to carry
/// the left channel at half amplitude, which is what -6 dB is.
#[test]
fn an_audio_map_writes_the_gained_lane_into_the_package() {
    let dir = TempDir::new().unwrap();
    let wav = dir.path().join("stereo.wav");
    write_stereo_ramp_wav(&wav);
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--keep-intermediates",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Mapped",
            "--video",
            &clip.to_string_lossy(),
            "--audio",
            &wav.to_string_lossy(),
            "--audio-map",
            "1:L,2:R,1:C@-6",
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("IMP created"));

    let mapped = output.join("audio_mapped.wav");
    let mut reader = hound::WavReader::open(&mapped).expect("the mapped wav");
    assert_eq!(reader.spec().channels, 3);
    let samples: Vec<i32> = reader.samples::<i32>().map(|s| s.unwrap()).collect();
    let half = 10f64.powf(-6.0 / 20.0);
    for frame in 1..samples.len() / 3 {
        let left = samples[frame * 3] as f64;
        let centre = samples[frame * 3 + 2] as f64;
        assert!(
            (centre - left * half).abs() <= 1.0,
            "frame {frame}: centre {centre} is not {half} of {left}"
        );
    }
}

/// A rising stereo ramp, so a gained lane is checked sample by sample. 24-bit
/// because that is what the wrap carries, so the gain is read at the depth it
/// was mixed at with no widening in between.
fn write_stereo_ramp_wav(path: &std::path::Path) {
    let spec = hound::WavSpec {
        channels: 2,
        sample_rate: 48_000,
        bits_per_sample: 24,
        sample_format: hound::SampleFormat::Int,
    };
    let mut writer = hound::WavWriter::create(path, spec).unwrap();
    for frame in 0..48_000i32 {
        let sample = frame % 30_000;
        writer.write_sample(sample).unwrap();
        writer.write_sample(-sample).unwrap();
    }
    writer.finalize().unwrap();
}

/// The appearance flags reach postkit's parsers, so a value it cannot read has
/// to name the flag that carried it, and a flag with no burn to style has to
/// name itself rather than the group.
#[test]
fn a_burn_appearance_flag_is_refused_by_name() {
    let dir = TempDir::new().unwrap();
    let srt = dir.path().join("cues.srt");
    std::fs::write(&srt, "1\n00:00:00,000 --> 00:00:02,000\nhello\n\n").unwrap();
    let clip = dir.path().join("clip.mov");
    std::fs::write(&clip, b"not really a movie").unwrap();

    let create = |extra: &[&str], with_burn: bool| {
        let mut command = cmd();
        command.args([
            "create",
            "-o",
            &dir.path().join("out").to_string_lossy(),
            "-t",
            "Burn",
            "--video",
            &clip.to_string_lossy(),
        ]);
        if with_burn {
            command.args(["--burn-subtitle", &srt.to_string_lossy()]);
        }
        command.args(extra);
        command
    };

    for (mut command, needle) in [
        (
            create(&["--burn-colour", "octarine"], true),
            "--burn-colour: octarine is not a colour",
        ),
        (
            create(&["--burn-effect-colour", "12345"], true),
            "--burn-effect-colour: 12345 is not a colour",
        ),
        (
            create(&["--burn-effect", "glow"], true),
            "--burn-effect: glow is not an effect",
        ),
        (
            create(&["--burn-font-size", "0"], true),
            "burn-in appearance:",
        ),
        (
            create(&["--burn-font-size", "8"], false),
            "--burn-font-size needs --burn-subtitle",
        ),
        (
            create(&["--burn-fade-up", "250"], false),
            "--burn-fade-up needs --burn-subtitle",
        ),
        (
            create(&["--burn-margin", "10"], false),
            "--burn-margin needs --burn-subtitle",
        ),
        (
            create(&["--burn-line-height", "0.5"], true),
            "burn-in appearance: a line height",
        ),
    ] {
        command
            .assert()
            .failure()
            .stderr(predicate::str::contains(needle));
    }
}

/// `subtitle-convert` writes the named size and colour as the document's own
/// default style, so a cue that says nothing for itself lands at that look.
#[test]
fn subtitle_convert_writes_a_default_size_and_colour() {
    let dir = TempDir::new().unwrap();
    let srt = dir.path().join("cues.srt");
    std::fs::write(&srt, "1\n00:00:00,000 --> 00:00:02,000\nhello\n\n").unwrap();
    let ttml = dir.path().join("cues.ttml");

    cmd()
        .args([
            "subtitle-convert",
            "-i",
            &srt.to_string_lossy(),
            "-o",
            &ttml.to_string_lossy(),
            "--font-size",
            "6",
            "--colour",
            "FFFF00",
        ])
        .assert()
        .success();

    // a bare percent would be read against the parent's size, so 6% of the frame
    // height goes out as 6% of the 15-row cell grid, 0.9 cells
    let written = std::fs::read_to_string(&ttml).unwrap();
    assert!(
        written.contains(r#"tts:fontSize="0.900c""#),
        "ttml: {written}"
    );
    assert!(
        written.contains(r#"ttp:cellResolution="32 15""#),
        "a cell-relative size needs the grid it is against: {written}"
    );
    assert!(
        written.contains(r##"tts:color="#FFFF00FF""##),
        "ttml: {written}"
    );
    assert!(
        written.contains(r#"style="default""#),
        "the default style has to reach the cues: {written}"
    );

    cmd()
        .args([
            "subtitle-convert",
            "-i",
            &srt.to_string_lossy(),
            "-o",
            &ttml.to_string_lossy(),
            "--colour",
            "octarine",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("--colour: octarine is not"));
}

/// `create --check` is the pre-build pass: it has to refuse a job that cannot
/// finish and leave the output folder untouched, rather than encoding first.
#[test]
fn the_pre_build_check_refuses_a_trim_longer_than_the_clip() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--check",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Trimmed",
            "--video",
            &clip.to_string_lossy(),
            "--trim-start",
            "200f",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("leaves nothing of the 24 picture"));

    assert!(!output.exists(), "the check must write nothing");
}

/// A first cue a second in is the DoM four-second rule, and `--check` is where a
/// caller sees it without spending an encode.
#[test]
fn the_pre_build_check_prints_the_first_cue_hint() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let srt = dir.path().join("cues.srt");
    std::fs::write(
        &srt,
        "1\n00:00:01,000 --> 00:00:03,000\nA cue that starts early\n\n",
    )
    .unwrap();
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--check",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Early",
            "--video",
            &clip.to_string_lossy(),
            "--burn-subtitle",
            &srt.to_string_lossy(),
        ])
        .assert()
        .success()
        .stderr(predicate::str::contains("The first subtitle in cues.srt"))
        .stderr(predicate::str::contains("at least 4 seconds"));

    assert!(!output.exists(), "the check must write nothing");
}

#[test]
fn the_pre_build_check_prints_the_first_cue_hint_for_an_srt_subtitle_track() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let srt = dir.path().join("track.srt");
    std::fs::write(
        &srt,
        "1\n00:00:02,000 --> 00:00:04,000\nA cue that starts early\n\n",
    )
    .unwrap();
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--check",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Early",
            "--video",
            &clip.to_string_lossy(),
            "--subtitle",
            &srt.to_string_lossy(),
        ])
        .assert()
        .success()
        .stderr(predicate::str::contains("The first subtitle in track.srt"))
        .stderr(predicate::str::contains("at least 4 seconds"));

    assert!(!output.exists(), "the check must write nothing");
}

/// Nothing to say is the common case, and it has to say nothing rather than
/// inventing a hint.
#[test]
fn the_pre_build_check_is_quiet_on_a_clean_job() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--check",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Clean",
            "--video",
            &clip.to_string_lossy(),
            "--audio-lang",
            "en",
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("0 hint(s)"))
        .stdout(predicate::str::contains("hint:").not());

    assert!(!output.exists(), "the check must write nothing");
}

/// A language tag the package would refuse after the encode has to be refused
/// by `--check`, before any frame is compressed.
#[test]
fn the_pre_build_check_refuses_a_malformed_audio_language() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--check",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Language",
            "--video",
            &clip.to_string_lossy(),
            "--audio-lang",
            "de_DE",
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains(
            "invalid RFC 5646 language tag: de_DE",
        ));

    assert!(!output.exists(), "the check must write nothing");
}

const SUBTITLED_CLIP_FRAMES: u32 = 12;
const SUBTITLED_CLIP_RATE: &str = "24";

fn wrapped_timed_text(imp: &Path) -> String {
    let track_file = package_file(imp, "SUBTITLE_");
    let mut reader = asdcplib::as02::timed_text::MxfReader::new();
    reader
        .open_read(&track_file.to_string_lossy())
        .expect("the timed text MXF opens");
    let mut document = vec![0u8; std::fs::metadata(&track_file).unwrap().len() as usize];
    let read = reader
        .read_timed_text_resource(&mut document, None, None)
        .expect("the timed text document");
    document.truncate(read);
    String::from_utf8(document).unwrap()
}

fn subtitled_imp(dir: &Path, subtitle: &Path, extra: &[&str]) -> PathBuf {
    let clip = dir.join("clip.mov");
    synthesize_solid_clip(&clip, "red", SUBTITLED_CLIP_FRAMES, SUBTITLED_CLIP_RATE);
    let subtitle = subtitle.to_string_lossy();
    let mut arguments = vec!["--subtitle", &subtitle];
    arguments.extend_from_slice(extra);
    create_imp(dir, "subtitled", &clip, &arguments)
}

const BLURRED_ASS: &str = "[Script Info]\nTitle: t\n\n\
[V4+ Styles]\n\
Format: Name, Fontname, Fontsize, PrimaryColour, Bold, Italic, Underline, Alignment\n\
Style: Default,Arial,40,&H00FFFFFF,0,0,0,2\n\n\
[Events]\n\
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n\
Dialogue: 0,0:00:00.10,0:00:00.40,Default,,0,0,0,,{\\blur3}hello\n";

#[test]
fn a_dropped_ass_override_tag_is_reported_once_per_create() {
    let dir = TempDir::new().unwrap();
    let ass = dir.path().join("cues.ass");
    std::fs::write(&ass, BLURRED_ASS).unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_solid_clip(&clip, "red", SUBTITLED_CLIP_FRAMES, SUBTITLED_CLIP_RATE);

    for (flag, warning) in [
        ("--subtitle", "unsupported ASS override tag \\blur"),
        (
            "--burn-subtitle",
            "ASS override tag not modelled, dropped: \\blur",
        ),
    ] {
        for check in [false, true] {
            let imp = dir
                .path()
                .join(format!("{}_{check}", flag.trim_start_matches('-')));
            let mut command = cmd();
            command
                .args(["create", "-o", &imp.to_string_lossy(), "-t", "Blurred"])
                .args(["--video", &clip.to_string_lossy()])
                .args([flag, &ass.to_string_lossy()]);
            if check {
                command.arg("--check");
            }
            let run = command.assert().success();
            let stderr = String::from_utf8_lossy(&run.get_output().stderr).into_owned();
            let warnings = stderr.lines().filter(|line| line.contains(warning)).count();
            assert_eq!(
                warnings, 1,
                "{flag} with check {check} printed the warning {warnings} times: {stderr}"
            );
        }
    }
}

/// An SRT is converted to IMSC on the way in, since the track file carries TTML.
#[test]
fn an_srt_subtitle_is_packaged_as_imsc() {
    let dir = TempDir::new().unwrap();
    let srt = dir.path().join("cues.srt");
    std::fs::write(&srt, "1\n00:00:00,100 --> 00:00:00,400\nhello\n\n").unwrap();
    let imp = subtitled_imp(dir.path(), &srt, &["--subtitle-lang", "de-DE"]);

    let document = wrapped_timed_text(&imp);
    assert!(
        document.contains(r#"<tt xmlns="http://www.w3.org/ns/ttml""#),
        "{document}"
    );
    assert!(document.contains(r#"xml:lang="de-DE""#), "{document}");
    assert!(
        document.contains(r#"<p begin="00:00:00.100" end="00:00:00.400" region="r0">hello</p>"#),
        "{document}"
    );
    let scratch: Vec<_> = std::fs::read_dir(&imp)
        .unwrap()
        .filter_map(|entry| Some(entry.ok()?.file_name().to_string_lossy().into_owned()))
        .filter(|name| name.starts_with(imfwizard_core::source_edits::CONVERTED_SUBTITLE_PREFIX))
        .collect();
    assert!(
        scratch.is_empty(),
        "the converted document shipped: {scratch:?}"
    );
}

/// Authored TTML is the deliverable itself, so it is wrapped byte for byte.
#[test]
fn a_ttml_subtitle_is_wrapped_unchanged() {
    let dir = TempDir::new().unwrap();
    let ttml = dir.path().join("cues.ttml");
    let authored = r#"<?xml version="1.0" encoding="UTF-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter"
    ttp:profile="http://www.w3.org/ns/ttml/profile/imsc1/text" xml:lang="en">
  <body><div>
    <p begin="00:00:00.100" end="00:00:00.400">authored</p>
  </div></body>
</tt>
"#;
    std::fs::write(&ttml, authored).unwrap();
    let imp = subtitled_imp(dir.path(), &ttml, &[]);

    assert_eq!(wrapped_timed_text(&imp), authored);
}

/// A subtitle format with no reader has to be refused by the pre-build check,
/// not wrapped as given.
#[test]
fn the_pre_build_check_refuses_a_subtitle_format_it_cannot_read() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let sbv = dir.path().join("cues.sbv");
    std::fs::write(&sbv, "0:00:01.000,0:00:02.000\nhello\n").unwrap();
    let output = dir.path().join("imp");

    cmd()
        .args([
            "create",
            "--check",
            "-o",
            &output.to_string_lossy(),
            "-t",
            "Unreadable",
            "--video",
            &clip.to_string_lossy(),
            "--subtitle",
            &sbv.to_string_lossy(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains(
            "cues.sbv is not a subtitle format imfwizard reads",
        ));

    assert!(!output.exists(), "the check must write nothing");
}

/// The conversion runs before the trim, so a trimmed SRT job packages IMSC whose
/// cues moved with the picture.
#[test]
fn a_trimmed_srt_job_packages_the_trimmed_imsc() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("clip.mov");
    synthesize_clip(&clip, 1920, 1080);
    let srt = dir.path().join("cues.srt");
    std::fs::write(&srt, "1\n00:00:00,500 --> 00:00:00,900\nhello\n\n").unwrap();

    let imp = create_imp(
        dir.path(),
        "trimmed",
        &clip,
        &[
            "--subtitle",
            &srt.to_string_lossy(),
            "--audio-lang",
            "fr",
            "--trim-start",
            "6f",
            "--keep-intermediates",
        ],
    );

    let document = wrapped_timed_text(&imp);
    assert!(document.contains(r#"xml:lang="fr""#), "{document}");
    assert!(
        document.contains(r#"<p begin="00:00:00.250" end="00:00:00.650" region="r0">hello</p>"#),
        "{document}"
    );
    assert!(
        imp.join(format!(
            "{}0.ttml",
            imfwizard_core::source_edits::CONVERTED_SUBTITLE_PREFIX
        ))
        .is_file(),
        "--keep-intermediates has to keep the converted document"
    );
}

// ─── to-dcp ───────────────────────────────────────────────────────────────

const FRAME_READ_BUFFER_BYTES: usize = 16 * 1024 * 1024;
const MAX_12_BIT_CODE: u16 = 4095;
// how far a centre pixel may drift after two lossy encodes and a yuv420p round trip
const XYZ_CODE_TOLERANCE: i32 = 60;
const MXF_HEADER_SIZE: u32 = 16384;
const CINEMA_TRACK_FILE_UUID: [u8; 16] = [
    0x21, 0x1a, 0x4f, 0x0c, 0x7b, 0x33, 0x4e, 0x18, 0x9c, 0x5d, 0x60, 0x2f, 0xa1, 0x88, 0x0e, 0x74,
];

fn synthesize_solid_clip(path: &Path, colour: &str, frames: u32, rate: &str) {
    let output = std::process::Command::new("ffmpeg")
        .args([
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            &format!("color=c={colour}:s=1920x1080:r={rate}"),
            "-frames:v",
            &frames.to_string(),
            "-pix_fmt",
            "yuv420p",
            "-an",
        ])
        .arg(path)
        .output()
        .expect("ffmpeg");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

fn create_imp(dir: &Path, name: &str, clip: &Path, extra: &[&str]) -> PathBuf {
    let imp = dir.join(name);
    let mut command = cmd();
    command.args([
        "create",
        "-o",
        &imp.to_string_lossy(),
        "-t",
        name,
        "--video",
        &clip.to_string_lossy(),
    ]);
    command.args(extra);
    command.assert().success();
    imp
}

fn create_red_imp(dir: &Path, name: &str, rate: &str, extra: &[&str]) -> PathBuf {
    let clip = dir.join(format!("{name}.mov"));
    synthesize_solid_clip(&clip, "red", 4, rate);
    create_imp(dir, name, &clip, extra)
}

fn read_frame(mxf: &Path, index: u32) -> Vec<u8> {
    let mut reader = asdcplib::jp2k::MxfReader::new();
    reader
        .open_read(&mxf.to_string_lossy())
        .expect("open DCP picture");
    let mut buf = vec![0u8; FRAME_READ_BUFFER_BYTES];
    let read = reader
        .read_frame(index, &mut buf, None, None)
        .expect("read DCP picture frame");
    buf.truncate(read);
    buf
}

fn cpl_text(dcp: &Path) -> String {
    let cpl = std::fs::read_dir(dcp)
        .unwrap()
        .filter_map(|e| e.ok().map(|e| e.path()))
        .find(|p| {
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with("CPL_"))
        })
        .expect("the DCP has a CPL");
    std::fs::read_to_string(cpl).unwrap()
}

/// An IMP imfwizard made carries IMF profile Rec.709 RGB, which no projector
/// takes, so `to-dcp` has to decode it, convert it to X'Y'Z' and re-encode it
/// under the cinema profile.
#[test]
fn to_dcp_transcodes_an_imf_picture_to_cinema_xyz() {
    let dir = TempDir::new().unwrap();
    let imp = create_red_imp(dir.path(), "red", "24", &[]);
    let dcp = dir.path().join("dcp");

    cmd()
        .args([
            "to-dcp",
            "-i",
            &imp.to_string_lossy(),
            "-o",
            &dcp.to_string_lossy(),
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("transcoded"))
        .stdout(predicate::str::contains("2K"));

    let codestream = read_frame(&dcp.join("picture.mxf"), 0);
    let header = postkit::j2k::parse_j2k_header(&codestream).expect("a JPEG 2000 codestream");
    assert_eq!(
        postkit::j2k::J2kProfile::from(header.profile),
        postkit::j2k::J2kProfile::Cinema2k,
        "RSIZ {:#06x} is not the 2K cinema profile",
        header.profile
    );

    let decoded = postkit::grok_decoder::decode(codestream, 0).expect("decode the DCP frame");
    let centre =
        (decoded.height as usize / 2) * decoded.width as usize + decoded.width as usize / 2;
    let expected = postkit::colour::DcdmTransform::to_xyz(postkit::colour::ColourSpace::Rec709)
        .unwrap()
        .pixel([u16::MAX, 0, 0], MAX_12_BIT_CODE);
    for (component, (samples, want)) in decoded.components.iter().zip(expected).enumerate() {
        let got = samples[centre];
        assert!(
            (got - want as i32).abs() <= XYZ_CODE_TOLERANCE,
            "component {component} is {got}, not the X'Y'Z' of Rec.709 red ({want})"
        );
    }

    assert!(
        cpl_text(&dcp).contains("<EditRate>24 1</EditRate>"),
        "the DCP edit rate must match the IMP's"
    );
}

/// Picture already in a cinema profile is copied, not compressed again.
#[test]
fn to_dcp_rewraps_dci_cinema_picture_unchanged() {
    let dir = TempDir::new().unwrap();
    let imp = create_red_imp(dir.path(), "red", "24", &[]);
    let dcp = dir.path().join("dcp");
    cmd()
        .args([
            "to-dcp",
            "-i",
            &imp.to_string_lossy(),
            "-o",
            &dcp.to_string_lossy(),
        ])
        .assert()
        .success();

    // rewrap the DCP's own cinema codestreams into an AS-02 track file with
    // asdcplib, because postkit refuses to put X'Y'Z' essence in an IMF wrap
    let cinema_imp = dir.path().join("cinema_imp");
    std::fs::create_dir_all(&cinema_imp).unwrap();
    let mut reader = asdcplib::jp2k::MxfReader::new();
    reader
        .open_read(&dcp.join("picture.mxf").to_string_lossy())
        .unwrap();
    let descriptor = reader.picture_descriptor().unwrap();
    let mut writer = asdcplib::as02::jp2k::MxfWriter::new();
    writer
        .open_write_hdr(
            &cinema_imp.join("picture.mxf").to_string_lossy(),
            &asdcplib::WriterInfo {
                asset_uuid: CINEMA_TRACK_FILE_UUID,
                ..Default::default()
            },
            &descriptor,
            &postkit::mxf_wrap::rec709_sdr_picture_colour(),
            MXF_HEADER_SIZE,
        )
        .unwrap();
    for index in 0..descriptor.container_duration {
        writer
            .write_frame(&read_frame(&dcp.join("picture.mxf"), index), None, None)
            .unwrap();
    }
    writer.finalize().unwrap();

    cmd()
        .args([
            "to-dcp",
            "-i",
            &cinema_imp.to_string_lossy(),
            "-o",
            &dir.path().join("dcp_rewrapped").to_string_lossy(),
        ])
        .assert()
        .success()
        .stdout(predicate::str::contains("rewrapped"));
}

/// A DCP edit rate is an integer from the DCI set, so 24000/1001 has to be
/// refused rather than written into the CPL as it stands.
#[test]
fn to_dcp_refuses_a_fractional_edit_rate() {
    let dir = TempDir::new().unwrap();
    let imp = create_red_imp(
        dir.path(),
        "ntsc",
        "24000/1001",
        &["--fps-num", "24000", "--fps-den", "1001"],
    );

    cmd()
        .args([
            "to-dcp",
            "-i",
            &imp.to_string_lossy(),
            "-o",
            &dir.path().join("dcp").to_string_lossy(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("24000/1001"));
}

/// PQ picture needs a tone map before it is cinema colour, and there is none.
#[test]
fn to_dcp_refuses_pq_picture_by_name() {
    let dir = TempDir::new().unwrap();
    let imp = create_red_imp(dir.path(), "pq", "24", &["--hdr", "pq-bt2020"]);

    cmd()
        .args([
            "to-dcp",
            "-i",
            &imp.to_string_lossy(),
            "-o",
            &dir.path().join("dcp").to_string_lossy(),
        ])
        .assert()
        .failure()
        .stderr(predicate::str::contains("ST 2084"))
        .stderr(predicate::str::contains("tone map"));
}

// ─── source colour conversion ─────────────────────────────────────────────

// how far a centre pixel may drift after a yuv420p round trip and a lossy encode
const CONVERTED_CODE_TOLERANCE: i32 = 60;
// how far the three channels of a converted neutral may drift apart
const NEUTRAL_CODE_TOLERANCE: i32 = 8;
// the 16-bit code ffmpeg's color=c=gray decodes back to
const GREY_SOURCE_CODE: u16 = 32_896;
const EIGHT_TO_SIXTEEN_BIT: u16 = 257;

fn imp_centre_pixel(imp: &Path) -> [i32; 3] {
    let mxf = std::fs::read_dir(imp)
        .unwrap()
        .filter_map(|entry| entry.ok().map(|entry| entry.path()))
        .find(|path| {
            path.file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.starts_with(imfwizard_core::imp::PICTURE_PREFIX))
        })
        .expect("the IMP has a picture track file");

    let mut reader = asdcplib::as02::jp2k::MxfReader::new();
    reader
        .open_read(&mxf.to_string_lossy())
        .expect("open the IMP picture");
    let mut buf = vec![0u8; FRAME_READ_BUFFER_BYTES];
    let read = reader
        .read_frame(0, &mut buf, None, None)
        .expect("read the first IMP picture frame");
    buf.truncate(read);

    let decoded = postkit::grok_decoder::decode(buf, 0).expect("decode the IMP frame");
    let centre =
        (decoded.height as usize / 2) * decoded.width as usize + decoded.width as usize / 2;
    [
        decoded.components[0][centre],
        decoded.components[1][centre],
        decoded.components[2][centre],
    ]
}

/// The essence descriptor declares Rec.709 RGB, so a P3-D65 master has to reach
/// the codestream converted. P3 red is outside the Rec.709 gamut and lands on
/// Rec.709 red; the brown sits inside it and every channel moves.
#[test]
fn a_p3d65_source_is_converted_to_rec709_rgb() {
    let dir = TempDir::new().unwrap();
    let transform =
        postkit::colour::Rec709Transform::from_space(postkit::colour::ColourSpace::P3D65).unwrap();

    for (name, source) in [
        ("red", [u16::MAX, 0, 0]),
        (
            "0x996633",
            [
                0x99 * EIGHT_TO_SIXTEEN_BIT,
                0x66 * EIGHT_TO_SIXTEEN_BIT,
                0x33 * EIGHT_TO_SIXTEEN_BIT,
            ],
        ),
    ] {
        let clip = dir.path().join(format!("p3d65_{name}.mov"));
        synthesize_solid_clip(&clip, name, 2, "24");
        let imp = create_imp(
            dir.path(),
            &format!("p3d65_{name}"),
            &clip,
            &["--source-colourspace", "p3d65"],
        );

        let expected = transform.pixel(source, MAX_12_BIT_CODE);
        let centre = imp_centre_pixel(&imp);
        for (component, (got, want)) in centre.iter().zip(expected).enumerate() {
            assert!(
                (got - want as i32).abs() <= CONVERTED_CODE_TOLERANCE,
                "component {component} of {name} is {got}, not the Rec.709 of the P3-D65 \
                 source ({want}); centre {centre:?}"
            );
        }
    }
}

/// Rec.2020 is linearised at gamma 2.4 and re-encoded at 2.2, so a neutral stays
/// neutral but sits at a different level: the level is what proves the transform
/// ran.
#[test]
fn a_rec2020_source_keeps_a_neutral_neutral_at_the_converted_level() {
    let dir = TempDir::new().unwrap();
    let clip = dir.path().join("rec2020_grey.mov");
    synthesize_solid_clip(&clip, "gray", 2, "24");
    let imp = create_imp(
        dir.path(),
        "rec2020",
        &clip,
        &["--source-colourspace", "rec2020"],
    );

    let expected =
        postkit::colour::Rec709Transform::from_space(postkit::colour::ColourSpace::Rec2020)
            .unwrap()
            .pixel([GREY_SOURCE_CODE; 3], MAX_12_BIT_CODE);
    let centre = imp_centre_pixel(&imp);
    let spread = centre.iter().max().unwrap() - centre.iter().min().unwrap();
    assert!(
        spread <= NEUTRAL_CODE_TOLERANCE,
        "the converted grey is not neutral: {centre:?}"
    );
    for (component, (got, want)) in centre.iter().zip(expected).enumerate() {
        assert!(
            (got - want as i32).abs() <= CONVERTED_CODE_TOLERANCE,
            "component {component} is {got}, not the Rec.709 of Rec.2020 grey ({want}); \
             centre {centre:?}"
        );
    }
}

/// `serve` really listens: the command is started on a free port and answers
/// its health endpoint over TCP before it is killed.
#[test]
fn serve_answers_health_over_http() {
    use std::io::{Read, Write};

    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);

    let mut child = std::process::Command::new(assert_cmd::cargo::cargo_bin("imfwizard"))
        .args([
            "serve",
            "--bind",
            &format!("127.0.0.1:{port}"),
            "--api-key",
            "k",
        ])
        .spawn()
        .unwrap();

    let mut response = String::new();
    for _ in 0..200 {
        let Ok(mut stream) = std::net::TcpStream::connect(("127.0.0.1", port)) else {
            std::thread::sleep(std::time::Duration::from_millis(50));
            continue;
        };
        stream
            .write_all(
                b"GET /api/v1/health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n",
            )
            .unwrap();
        stream.read_to_string(&mut response).unwrap();
        break;
    }
    child.kill().unwrap();
    child.wait().unwrap();

    assert!(
        response.starts_with("HTTP/1.1 200 OK"),
        "serve never answered on port {port}: {response:?}"
    );
    assert!(response.contains(r#""status":"ok""#), "{response}");
}
