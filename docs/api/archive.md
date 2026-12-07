# Archive

[Русская версия](archive_RU.md)

> The v0.32.0 release does not change the archive media-server contract or its
> evidence status. It reuses the same Confirmed ranges/HLS behavior for
> standalone cameras through privacy-safe Home Assistant services.

## Recording ranges

**Status: Confirmed**

Archive availability is queried from the camera media server using `token_r`:

```text
https://<MEDIA_SERVER>/<CAMERA_NUMBER>/recording_status.json?from=0&request=ranges&token=<TOKEN_R>
```

Observed response contains recording intervals shaped like:

```json
{
  "from": 1700000000,
  "duration": 3600
}
```

`from` is a Unix timestamp and `duration` is expressed in seconds.

The tested camera returned multiple such ranges. Clients should not assume continuous recording: request ranges first and validate that the requested interval is covered.

## Archive HLS

**Status: Confirmed**

Tested archive playlist form:

```text
https://<MEDIA_SERVER>/<CAMERA_NUMBER>/archive-<START_UNIX>-<DURATION>.m3u8?token=<TOKEN_R>
```

The tested request returned HTTP 200.

- `<START_UNIX>` — requested start time as Unix timestamp.
- `<DURATION>` — clip duration in seconds.

## Arbitrary direct MP4

**Status: Not supported in the tested form**

The following form was explicitly tested:

```text
https://<MEDIA_SERVER>/<CAMERA_NUMBER>/archive-<START_UNIX>-<DURATION>.mp4?token=<TOKEN_R>
```

The tested server returned **HTTP 403**.

The rejection applies to the playback token `token_r`. The Android client uses a separate token for downloading a file.

## Direct MP4 with `token_d`

**Status: Confirmed on the tested intercom and standalone camera; opt-in in the integration.**

The Android client requests `number` and `token_d` from `cameras/this/`. The request binds the token to the camera, Unix start time and duration in seconds through `token_d_start` and `token_d_duration`. The media server returns an MP4 for that interval. Android's download dialog enters durations in minutes and sets the start to the minute. Live checks accepted 20 and 60 seconds, and accepted a 60-second clip with an unaligned start. Both tested cameras rejected 19-second download-token requests. The integration uses HLS and FFmpeg for clips shorter than 20 seconds, measured after clipping to a contiguous recording range.

Enable **Try direct UCAMS MP4 export (experimental)** in the integration options to try this for manual and automatic exports. The integration first clips the request to a contiguous recording range. It keeps the download token in memory and commits the MP4 to Home Assistant Media only after the transfer and basic container validation complete. Provider rejection, an incomplete file or an invalid MP4 falls back to HLS and FFmpeg. Successful new exports report `export_method` as `direct` or `ffmpeg`.

## Working MP4 export strategy

**Status: Confirmed in this project**

The Home Assistant integration exports MP4 by:

1. validating the requested time window against archive ranges;
2. opening the archive HLS playlist;
3. using ffmpeg stream copy (`-c copy`) to remux the media into MP4;
4. storing the resulting file in Home Assistant Media.

This avoids transcoding when the source codecs are MP4-compatible.

## Archive depth

Camera metadata can expose tariff/archive information such as `dvr_hours`. The tested camera reported a five-day archive depth (120 hours).

**Status: Observed; tariff and archive depth are account/camera dependent.**

## Time handling

Use timezone-aware datetimes at API/application boundaries. Convert to Unix timestamps only for media-server requests that explicitly require Unix time. Do not silently reinterpret a timestamp by replacing its timezone.
