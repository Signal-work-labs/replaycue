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
const FULL_DURATION_S: u64 = 8 * 3600;
const FULL_OUTPUT: u64 = 2 * 1024 * 1024 * 1024;
const ASR_RATE: u32 = 16000;
const MAX_PACKET_FRAMES: usize = 262_144;

fn invalid(text: &'static str) -> Box<dyn Error> {
    io::Error::new(io::ErrorKind::InvalidData, text).into()
}

// Streaming 96-tap polyphase sinc. Preserve exact source frame accounting
// and retain only a packet plus the filter's history/lookahead, never the
// original high-rate recording on disk or in memory.
struct Resampler {
    hz: u32,
    channels: usize,
    gcd: u32,
    weights: Vec<[f64; 96]>,
    buffer: Vec<[i16; 2]>,
    base: u64,
    total: u64,
    next: u64,
}
impl Resampler {
    fn new(hz: u32, channels: usize) -> Self {
        let (mut a, mut b) = (hz, ASR_RATE);
        while b != 0 {
            (a, b) = (b, a % b);
        }
        let phases = ASR_RATE / a;
        let cutoff = (f64::from(ASR_RATE) / f64::from(hz)).min(1.0) * 0.94;
        let weights = (0..phases)
            .map(|phase| {
                let mut w = [0.0; 96];
                let frac = f64::from(phase) / f64::from(phases);
                for t in -47i32..=48 {
                    let d = frac - f64::from(t);
                    let x = cutoff * d * std::f64::consts::PI;
                    let sinc = if x == 0.0 { 1.0 } else { x.sin() / x };
                    if d.abs() <= 48.0 {
                        w[(t + 47) as usize] =
                            cutoff * sinc * (0.5 + 0.5 * (std::f64::consts::PI * d / 48.0).cos());
                    }
                }
                w
            })
            .collect();
        Self {
            hz,
            channels,
            gcd: a,
            weights,
            buffer: Vec::new(),
            base: 0,
            total: 0,
            next: 0,
        }
    }

    fn push(&mut self, samples: &[i16], writers: &mut [Wav], max_bytes: u64) -> Result<()> {
        for frame in samples.chunks_exact(self.channels) {
            self.buffer
                .push([frame[0], if self.channels == 2 { frame[1] } else { 0 }]);
        }
        self.total += (samples.len() / self.channels) as u64;
        self.render(false, writers, max_bytes)
    }

    fn render(&mut self, finish: bool, writers: &mut [Wav], max_bytes: u64) -> Result<()> {
        let expected =
            (self.total * u64::from(ASR_RATE) + u64::from(self.hz) / 2) / u64::from(self.hz);
        let quiet = self.buffer.iter().all(|s| *s == [0, 0]);
        while self.next < expected {
            let pos = self.next * u64::from(self.hz);
            let center = pos / u64::from(ASR_RATE);
            if !finish && center + 48 >= self.total {
                break;
            }
            if (self.next + 1) * self.channels as u64 * 2 > max_bytes {
                return Err(invalid("normalized PCM exceeds output bounds"));
            }
            let mut sum = [0.0f64; 2];
            let mut norm = 0.0;
            if !quiet {
                let phase = ((pos % u64::from(ASR_RATE)) / u64::from(self.gcd)) as usize;
                for t in -47i64..=48 {
                    let i = center as i64 + t;
                    if i < 0 || i as u64 >= self.total {
                        continue;
                    }
                    let idx = (i as u64)
                        .checked_sub(self.base)
                        .ok_or_else(|| invalid("resampler lost filter history"))?
                        as usize;
                    let sample = self
                        .buffer
                        .get(idx)
                        .ok_or_else(|| invalid("resampler lookahead missing"))?;
                    let w = self.weights[phase][(t + 47) as usize];
                    for c in 0..self.channels {
                        sum[c] += f64::from(sample[c]) * w;
                    }
                    norm += w;
                }
                if !norm.is_finite() || norm.abs() < 1e-12 {
                    return Err(invalid("invalid resample weight"));
                }
            }
            for c in 0..self.channels {
                let q = if quiet {
                    0
                } else {
                    (sum[c] / norm).round().clamp(-32768.0, 32767.0) as i16
                };
                writers[c].write_sample(q)?;
            }
            self.next += 1;
        }
        let keep = ((self.next * u64::from(self.hz)) / u64::from(ASR_RATE))
            .saturating_sub(47)
            .min(self.total);
        let discard = (keep - self.base) as usize;
        self.buffer.drain(..discard);
        self.base = keep;
        if finish && self.next != expected {
            return Err(invalid("normalized frame count mismatch"));
        }
        Ok(())
    }
}

fn decode(
    input: &Path,
    output: &Path,
    max_duration_s: u64,
    max_pcm_bytes: u64,
    normalize: bool,
) -> Result<()> {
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
    let mut resampler: Option<Resampler> = None;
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
                (d - 0.100).max(0.0)
                    * f64::from(if normalize { ASR_RATE } else { rate })
                    * n as f64
                    * 2.0
                    > max_pcm_bytes as f64
            }) {
                return Err(invalid("declared recording exceeds PCM byte limit"));
            }
            layout = Some((rate, n));
            if normalize && rate != ASR_RATE {
                resampler = Some(Resampler::new(rate, n));
            }
            for channel in 0..n {
                let spec = hound::WavSpec {
                    channels: 1,
                    sample_rate: if normalize { ASR_RATE } else { rate },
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
        let output_frames = if normalize {
            (frames * u64::from(ASR_RATE) + u64::from(rate) / 2) / u64::from(rate)
        } else {
            frames
        };
        if frames > max_duration_s * u64::from(rate) || output_frames * n as u64 * 2 > max_pcm_bytes
        {
            return Err(invalid("decoded recording exceeds output bounds"));
        }
        samples.resize(audio.samples_interleaved(), 0);
        audio.copy_to_slice_interleaved(&mut samples);
        if let Some(resampler) = &mut resampler {
            resampler.push(&samples, &mut writers, max_pcm_bytes)?;
        } else {
            for frame in samples.chunks_exact(n) {
                for (i, sample) in frame.iter().enumerate() {
                    writers[i].write_sample(*sample)?;
                }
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
    if let Some(resampler) = &mut resampler {
        resampler.render(true, &mut writers, max_pcm_bytes)?;
    }
    for writer in writers {
        writer.finalize()?;
    }
    if normalize {
        let out = (frames * u64::from(ASR_RATE) + u64::from(rate) / 2) / u64::from(rate);
        println!("{{\"sample_rate\":{ASR_RATE},\"channels\":{channels},\"frames\":{out},\"source_rate\":{rate},\"source_frames\":{frames}}}");
    } else {
        println!("{{\"sample_rate\":{rate},\"channels\":{channels},\"frames\":{frames}}}");
    }
    Ok(())
}

fn requested_limits(args: &[std::ffi::OsString]) -> Result<(u64, u64, bool)> {
    if args.len() == 2 {
        return Ok((MAX_DURATION_S, MAX_OUTPUT, false));
    }
    let normalize = args.len() == 7 && args[6] == "--resample-16k";
    if (args.len() != 6 && !normalize) || args[2] != "--max-seconds" || args[4] != "--max-pcm-bytes"
    {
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
    Ok((
        limit(
            &args[3],
            if normalize {
                FULL_DURATION_S
            } else {
                MAX_DURATION_S
            },
        )?,
        limit(&args[5], if normalize { FULL_OUTPUT } else { MAX_OUTPUT })?,
        normalize,
    ))
}

fn main() {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let (seconds, bytes, normalize) = match requested_limits(&args) {
        Ok(limits) => limits,
        Err(err) => {
            eprintln!("invalid decoder limits: {err}");
            eprintln!("usage: replaycue-audio-decode <local-input> <empty-output-dir> [--max-seconds N --max-pcm-bytes N [--resample-16k]]");
            std::process::exit(2);
        }
    };
    if let Err(err) = decode(
        Path::new(&args[0]),
        Path::new(&args[1]),
        seconds,
        bytes,
        normalize,
    ) {
        eprintln!("audio decode failed: {err}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    static NEXT: AtomicUsize = AtomicUsize::new(0);

    fn resampled(hz: u32, chunks: &[usize], input: &[i16]) -> Vec<i16> {
        let root = env::temp_dir().join(format!(
            "rc-resample-test-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir(&root).unwrap();
        let path = root.join("test.wav");
        let spec = hound::WavSpec {
            channels: 1,
            sample_rate: ASR_RATE,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        let mut writers =
            vec![
                hound::WavWriter::new(BufWriter::new(File::create(&path).unwrap()), spec).unwrap(),
            ];
        let mut r = Resampler::new(hz, 1);
        let mut used = 0;
        for n in chunks {
            r.push(&input[used..used + n], &mut writers, FULL_OUTPUT)
                .unwrap();
            used += n;
        }
        assert_eq!(used, input.len());
        r.render(true, &mut writers, FULL_OUTPUT).unwrap();
        for w in writers {
            w.finalize().unwrap();
        }
        let data = hound::WavReader::open(path)
            .unwrap()
            .samples::<i16>()
            .map(|v| v.unwrap())
            .collect();
        std::fs::remove_dir_all(root).unwrap();
        data
    }

    #[test]
    fn stream_chunk_boundaries_are_sample_exact() {
        for hz in [8000u32, 44100, 48000, 96000] {
            let input: Vec<i16> = (0..10003)
                .map(|i| ((i * 31 % 2001) - 1000) as i16)
                .collect();
            let one = resampled(hz, &[input.len()], &input);
            let many = resampled(hz, &[1, 47, 113, 4096, 5746], &input);
            assert_eq!(one, many, "rate {hz}");
            assert_eq!(
                one.len() as u64,
                (input.len() as u64 * ASR_RATE as u64 + hz as u64 / 2) / hz as u64
            );
        }
    }

    #[test]
    fn silence_and_constant_have_no_boundary_artifacts() {
        let zero = vec![0i16; 48000];
        assert!(resampled(48000, &[8191, 39809], &zero)
            .iter()
            .all(|x| *x == 0));
        let constant = vec![16384i16; 48000];
        assert!(resampled(48000, &[8191, 39809], &constant)
            .iter()
            .all(|x| (*x - 16384).abs() <= 1));
    }

    #[test]
    fn full_limits_require_explicit_normalized_mode() {
        let args = [
            "input",
            "out",
            "--max-seconds",
            "28800",
            "--max-pcm-bytes",
            "2147483648",
        ];
        let old: Vec<_> = args.iter().map(std::ffi::OsString::from).collect();
        assert!(requested_limits(&old).is_err());
        let mut full = old;
        full.push("--resample-16k".into());
        assert_eq!(
            requested_limits(&full).unwrap(),
            (FULL_DURATION_S, FULL_OUTPUT, true)
        );
    }
}
