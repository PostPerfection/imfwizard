//! Advisory findings gathered before the encode.
//!
//! Every rule is postkit's: this reads the plan into the facts the rules are
//! decided from. A hint is not a refusal, so the front ends print these and let
//! the build go on.

use std::path::Path;

use postkit::encode::{InputType, detect_input_type};
use postkit::hints::{
    AudioLevel, Hint, HintCue, SubtitleCues, audio_language_hint, audio_level_hint, subtitle_hints,
};
use postkit::timeline::{ClipSound, SoundTrack};

use crate::preflight::CreatePlan;
use crate::source_edits::TimedTextCue;
use crate::timeline_imp::TimelineImp;

/// What the hints are decided from. Kept apart from the probing so the rules can
/// be driven directly.
#[derive(Debug, Clone, Default)]
pub struct HintFacts {
    /// The measured level of each audio file the loudness pass could read.
    pub audio: Vec<AudioLevel>,
    /// Whether the composition carries sound at all, measured or not.
    pub has_audio: bool,
    pub audio_language: Option<String>,
    pub subtitles: Vec<SubtitleCues>,
    pub dropped_override_tag_messages: Vec<String>,
    pub fps: f64,
}

/// Every hint the job raises, probing the source for the numbers it needs.
pub fn gather_hints(plan: &CreatePlan) -> Vec<Hint> {
    hints_from(&probe_hint_facts(plan))
}

pub fn timeline_hints(build: &TimelineImp) -> Vec<String> {
    let timeline = &build.timeline;
    let shared_plan = CreatePlan {
        audio_language: build.audio_language.clone(),
        timed_text_language: build.timed_text_language.clone(),
        fps_num: timeline.fps.numerator,
        fps_den: timeline.fps.denominator,
        ..Default::default()
    };
    let clip_plans = timeline.clips.iter().enumerate().map(|(index, clip)| {
        (
            Some(format!(
                "clip {} ({})",
                index + 1,
                short_name(&clip.picture)
            )),
            CreatePlan {
                picture: Some(clip.picture.clone()),
                sound_from_picture: matches!(clip.sound, ClipSound::Embedded),
                audio_files: match &clip.sound {
                    ClipSound::File(path) => vec![path.clone()],
                    ClipSound::Embedded | ClipSound::None => Vec::new(),
                },
                timed_text_files: clip.subtitle.iter().cloned().collect(),
                ..shared_plan.clone()
            },
        )
    });
    let timeline_plan = CreatePlan {
        audio_files: match &timeline.sound {
            SoundTrack::Override(path) => vec![path.clone()],
            SoundTrack::PerClip => Vec::new(),
        },
        timed_text_files: timeline.subtitle.iter().cloned().collect(),
        ..shared_plan.clone()
    };
    let mut raised: Vec<String> = Vec::new();
    let mut hints = Vec::new();
    for (clip_label, plan) in clip_plans.chain([(None, timeline_plan)]) {
        for hint in gather_hints(&plan) {
            // one missing language would otherwise be raised once a clip
            if raised.contains(&hint.text) {
                continue;
            }
            raised.push(hint.text.clone());
            hints.push(match &clip_label {
                Some(label) => format!("{label}: {}", hint.text),
                None => hint.text,
            });
        }
    }
    hints
}

fn hints_from(facts: &HintFacts) -> Vec<Hint> {
    let mut hints = Vec::new();
    hints.extend(audio_level_hint(&facts.audio));
    hints.extend(audio_language_hint(
        facts.has_audio,
        facts.audio_language.as_deref(),
    ));
    hints.extend(subtitle_hints(&facts.subtitles, facts.fps));
    hints.extend(
        facts
            .dropped_override_tag_messages
            .iter()
            .map(|message| Hint {
                text: message.clone(),
            }),
    );
    hints
}

fn probe_hint_facts(plan: &CreatePlan) -> HintFacts {
    let fps = plan.fps();
    let audio = plan
        .audio_files
        .iter()
        .filter_map(|path| {
            // a WAV the true peak pass cannot read is the encode's problem to report
            postkit::loudness::measure_true_peak_dbtp(path)
                .ok()
                .map(|true_peak_dbtp| AudioLevel {
                    file: short_name(path),
                    true_peak_dbtp,
                })
        })
        .collect();

    let mut subtitles = Vec::new();
    let mut dropped_override_tag_messages = Vec::new();
    for path in &plan.timed_text_files {
        if let Ok(parsed) = crate::subtitle_convert::read_subtitle_cues(path, fps) {
            dropped_override_tag_messages.extend(
                parsed
                    .dropped_override_tags
                    .iter()
                    .map(|tag| crate::subtitle_convert::unsupported_override_tag_message(tag)),
            );
            subtitles.push(subtitle_cues(path, parsed.cues));
        }
    }
    if let Some(burn) = &plan.burn_subtitle
        && let Ok(parsed) = crate::subtitle_burn::load_styled_cues(burn, fps)
    {
        dropped_override_tag_messages.extend(
            parsed
                .dropped_override_tags
                .iter()
                .map(|tag| crate::subtitle_burn::dropped_override_tag_message(tag)),
        );
        let cues = parsed
            .cues
            .iter()
            .map(|cue| TimedTextCue::from_text(cue.start_ms, cue.end_ms, &cue.plain_text()))
            .collect();
        subtitles.push(subtitle_cues(burn, cues));
    }

    HintFacts {
        audio,
        has_audio: !plan.audio_files.is_empty()
            || plan.atmos_frame_directory.is_some()
            || picture_sound_goes_in(plan),
        audio_language: plan.audio_language.clone(),
        subtitles,
        dropped_override_tag_messages,
        fps,
    }
}

fn picture_sound_goes_in(plan: &CreatePlan) -> bool {
    plan.sound_from_picture
        && plan
            .picture
            .as_deref()
            .filter(|picture| detect_input_type(picture) == InputType::Video)
            .and_then(crate::probe::probe_video)
            .is_some_and(|info| info.has_audio)
}

fn subtitle_cues(path: &Path, cues: Vec<TimedTextCue>) -> SubtitleCues {
    SubtitleCues {
        file: short_name(path),
        cues: cues
            .into_iter()
            .map(|cue| HintCue {
                start_ms: cue.start_ms,
                end_ms: cue.end_ms,
                lines: cue.lines,
            })
            .collect(),
    }
}

fn short_name(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| path.display().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every rule the composition is held to is reached, sound and subtitles
    /// both.
    #[test]
    fn a_job_raises_the_sound_and_the_subtitle_hints_together() {
        let facts = HintFacts {
            audio: vec![AudioLevel {
                file: "sound.wav".to_string(),
                true_peak_dbtp: -0.4,
            }],
            has_audio: true,
            audio_language: None,
            subtitles: vec![SubtitleCues {
                file: "subs.srt".to_string(),
                cues: vec![HintCue {
                    start_ms: 1_000,
                    end_ms: 3_000,
                    lines: vec!["hello".to_string()],
                }],
            }],
            dropped_override_tag_messages: Vec::new(),
            fps: 24.0,
        };
        let texts: Vec<String> = hints_from(&facts)
            .into_iter()
            .map(|hint| hint.text)
            .collect();

        assert!(
            texts.iter().any(|text| text.contains("-0.4 dBTP")),
            "{texts:?}"
        );
        assert!(
            texts.iter().any(|text| text.contains("no language set")),
            "{texts:?}"
        );
        assert!(
            texts
                .iter()
                .any(|text| text.contains("starts at 00:00:01.000")),
            "{texts:?}"
        );
    }

    #[test]
    fn a_clean_job_raises_nothing() {
        let facts = HintFacts {
            audio: vec![AudioLevel {
                file: "sound.wav".to_string(),
                true_peak_dbtp: -6.0,
            }],
            has_audio: true,
            audio_language: Some("en".to_string()),
            subtitles: vec![SubtitleCues {
                file: "subs.srt".to_string(),
                cues: vec![HintCue {
                    start_ms: 5_000,
                    end_ms: 7_000,
                    lines: vec!["a line".to_string()],
                }],
            }],
            dropped_override_tag_messages: Vec::new(),
            fps: 24.0,
        };
        assert_eq!(hints_from(&facts), vec![]);
    }
}
