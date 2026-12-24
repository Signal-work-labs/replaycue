#![forbid(unsafe_code)]
// Experimental local-only decoder. The caller owns a fresh private output directory.
// Never accepts URLs, opens external resources or decodes video tracks.
use std::{
    env,
    error::Error,
    fs::{File, OpenOptions},
    io::{self, BufWriter},
    path::Path,
};
use symphonia::{
    core::{
        codecs::audio::AudioDecoderOptions,
        formats::{probe::Hint, FormatOptions, TrackType},
        io::MediaSourceStream,
        meta::MetadataOptions,
    },
    default::{get_probe, register_enabled_codecs},
};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
type Wav = hound::WavWriter<BufWriter<File>>;
const MAX_INPUT: u64 = 512 * 1024 * 1024;
const MAX_DURATION_S: u64 = 7200;
const MAX_OUTPUT: u64 = 1024 * 1024 * 1024;
const MAX_PACKET_FRAMES: usize = 262_144;

fn invalid(text: &'static str) -> Box<dyn Error> {
    io::Error::new(io::ErrorKind::InvalidData, text).into()
}

fn decode(input: &Path, output: &Path, max_duration_s: u64, max_pcm_bytes: u64) -> Result<()> {
    if !output.is_dir() || output.read_dir()?.next().is_some() {
        return Err(invalid("expected an empty output directory"));
    }
    if !input.is_file() || input.symlink_metadata()?.file_type().is_symlink() {
        return Err(invalid("expected a local regular file"));
    }
    let file = File::open(input)?;
    let bytes = file.metadata()?.len();
    if bytes == 0 || bytes > MAX_INPUT {
        return Err(invalid("recording exceeds input bounds"));
    }
    let stream = MediaSourceStream::new(Box::new(file), Default::default());
    let mut hint = Hint::new();
    if let Some(ext) = input.extension().and_then(|s| s.to_str()) {
        hint.with_extension(ext);
    }
    let mut format = get_probe().probe(
        &hint,
        stream,
        FormatOptions::default(),
        MetadataOptions::default(),
    )?;
    let track = format
        .default_track(TrackType::Audio)
        .ok_or_else(|| invalid("recording has no audio track"))?;
    let track_id = track.id;
    let time_base = track
        .time_base
        .ok_or_else(|| invalid("audio timing unavailable"))?;
    let tick_seconds = f64::from(time_base.numer.get()) / f64::from(time_base.denom.get());
    let declared_duration = track
        .duration
        .map(|value| value.get() as f64 * tick_seconds);
    // Reject known overlong media before opening any PCM output. Packet
    // accounting below is authoritative when metadata is absent or false.
    if declared_duration.is_some_and(|d| d > max_duration_s as f64 + 0.100) {
        return Err(invalid("declared recording exceeds duration limit"));
    }
    let params = track
        .codec_params
        .as_ref()
        .and_then(|p| p.audio())
        .ok_or_else(|| invalid("audio codec unavailable"))?;
    let mut codecs = symphonia::core::codecs::registry::CodecRegistry::new();
    register_enabled_codecs(&mut codecs);
    #[cfg(feature = "opus")]
    codecs.register_audio_decoder::<symphonia_adapter_libopus::OpusDecoder>();
    let mut decoder = codecs.make_audio_decoder(params, &AudioDecoderOptions::default())?;
    let mut writers: Vec<Wav> = Vec::new();
    let mut layout: Option<(u32, usize)> = None;
    let mut frames: u64 = 0;
    let mut samples: Vec<i16> = Vec::new();
    while let Some(packet) = format.next_packet()? {
        if packet.track_id != track_id {
            continue;
        }
        // Fail closed on any decode failure. Never silently emit a shortened successful transcript.
        let audio = decoder.decode(&packet)?;
        if audio.is_empty() {
            continue;
        }
        let rate = audio.spec().rate();
        let n = audio.num_planes();
        if !(8000..=96000).contains(&rate)
            || !(1..=2).contains(&n)
            || audio.frames() > MAX_PACKET_FRAMES
        {
            return Err(invalid("unsupported or overlarge audio format"));
        }
        if let Some(previous) = layout {
            if previous != (rate, n) {
                return Err(invalid("audio format changes during recording"));
            }
        } else {
            if declared_duration.is_some_and(|d| {
                (d - 0.100).max(0.0) * f64::from(rate) * n as f64 * 2.0
                    > max_pcm_bytes as f64
            }) {
                return Err(invalid("declared recording exceeds PCM byte limit"));
            }
            layout = Some((rate, n));
            for channel in 0..n {
                let spec = hound::WavSpec {
                    channels: 1,
                    sample_rate: rate,
                    bits_per_sample: 16,
                    sample_format: hound::SampleFormat::Int,
                };
                let name = output.join(format!("channel-{}.wav", channel + 1));
                let out = OpenOptions::new().write(true).create_new(true).open(name)?;
                writers.push(hound::WavWriter::new(BufWriter::new(out), spec)?);
            }
        }
        // A genuine gap or substantial offset must not be silently collapsed.
        // Small codec frame encoders may include priming/padding: allow only 100ms.
        let packet_start = packet.pts.get() as f64 * tick_seconds;
        if (packet_start - frames as f64 / f64::from(rate)).abs() > 0.100 {
            return Err(invalid(
                "discontinuous audio timestamps; prototype refuses to shift evidence",
            ));
        }
        frames = frames
            .checked_add(audio.frames() as u64)
            .ok_or_else(|| invalid("frame overflow"))?;
        if frames > max_duration_s * u64::from(rate) || frames * n as u64 * 2 > max_pcm_bytes {
            return Err(invalid("decoded recording exceeds output bounds"));
        }
        samples.resize(audio.samples_interleaved(), 0);
        audio.copy_to_slice_interleaved(&mut samples);
        for frame in samples.chunks_exact(n) {
            for (i, sample) in frame.iter().enumerate() {
                writers[i].write_sample(*sample)?;
            }
        }
    }
    let (rate, channels) = layout.ok_or_else(|| invalid("recording has no decoded samples"))?;
    if frames == 0 {
        return Err(invalid("recording has no decoded frames"));
    }
    if let Some(declared) = declared_duration {
        if (declared - frames as f64 / f64::from(rate)).abs() > 0.100 {
            return Err(invalid(
                "decoded duration disagrees with declared audio duration",
            ));
        }
    }
    for writer in writers {
        writer.finalize()?;
    }
    println!("{{\"sample_rate\":{rate},\"channels\":{channels},\"frames\":{frames}}}");
    Ok(())
}

fn requested_limits(args: &[std::ffi::OsString]) -> Result<(u64, u64)> {
    if args.len() == 2 {
        return Ok((MAX_DURATION_S, MAX_OUTPUT));
    }
    if args.len() != 6 || args[2] != "--max-seconds" || args[4] != "--max-pcm-bytes" {
        return Err(invalid("expected --max-seconds N --max-pcm-bytes N"));
    }
    fn limit(arg: &std::ffi::OsStr, maximum: u64) -> Result<u64> {
        let value = arg.to_str().ok_or_else(|| invalid("limit must be UTF-8"))?;
        if value.is_empty() || !value.bytes().all(|b| b.is_ascii_digit()) {
            return Err(invalid("limit must be a positive integer"));
        }
        let value = value.parse::<u64>()?;
        if value == 0 || value > maximum {
            return Err(invalid("limit outside decoder hard bounds"));
        }
        Ok(value)
    }
    Ok((limit(&args[3], MAX_DURATION_S)?, limit(&args[5], MAX_OUTPUT)?))
}

fn main() {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let (seconds, bytes) = match requested_limits(&args) {
        Ok(limits) => limits,
        Err(err) => {
            eprintln!("invalid decoder limits: {err}");
            eprintln!("usage: replaycue-audio-decode <local-input> <empty-output-dir> [--max-seconds N --max-pcm-bytes N]");
            std::process::exit(2);
        }
    };
    if let Err(err) = decode(Path::new(&args[0]), Path::new(&args[1]), seconds, bytes) {
        eprintln!("audio decode failed: {err}");
        std::process::exit(1);
    }
}
