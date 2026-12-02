# Optional video toolchain

This isolated manual preview integrates yt-dlp, ClipsAI and FFmpeg with GitHub Actions, and checks an existing Postiz instance through its public API. It is not part of the live FPL news discovery, scheduling, verification or X delivery path.

## Run

After merging this change, open Actions → Video toolchain preview → Run workflow. Provide an HTTPS video URL only if you own the video or have permission to download, edit and redistribute it. Confirm the rights checkbox. Use non-confidential media: this is a public repository and workflow artifacts may be accessible to people with repository access. No cookies, DRM bypass or private credentials are supported for downloads.

The workflow installs dependencies in separate Python virtual environments. ClipsAI transcribes speech and selects clip ranges; FFmpeg exports up to five landscape/source-aspect MP4 previews (maximum 90 seconds each) and a JSON manifest. The artifact expires after three days. No uploads to social platforms take place; optionally upload clips to the Postiz media library. The upstream library is designed for speech-centric videos, not sports highlight detection.

## Postiz

Use an existing Postiz Cloud account or independently deploy Postiz on a persistent host following https://docs.postiz.com/quickstart. GitHub Actions runners cannot host the persistent application. In Postiz Settings → Developers → Public API generate a key, and store it as the GitHub Actions repository secret POSTIZ_API_KEY (never in a commit). For self-hosted Postiz, set the trusted HTTPS API base including /public/v1 as the repository variable POSTIZ_API_BASE. Cloud defaults to https://api.postiz.com/public/v1.

Enable the optional check_postiz input to verify the API key via GET /integrations. Only the integration count is printed. The check runs separately from the media-processing job. Enable upload_to_postiz to upload the generated MP4 clips to the Postiz media library after the preview job succeeds. This is opt-in, requires the same credentials, and does not create drafts, schedule posts or publish. Each clip is limited to 100 MiB. If an upload fails, inspect the media library before retrying because a rerun may duplicate successful uploads. A draft/publishing adapter and an authorized publishing policy remain separate changes.

## Limitations

ClipsAI 0.2.1 is pinned; yt-dlp and the upstream WhisperX Git dependency are not yet locked. The dependency resolution, model download, and full media run must be verified on a runner before production use. GPU or model-specific changes may be needed. Speaker-aware vertical reframing is not enabled; it requires additional model permissions and configuration. Existing scheduled FPL jobs and X publishing remain unchanged.

Upstream projects: https://github.com/yt-dlp/yt-dlp, https://github.com/ClipsAI/clipsai, https://github.com/gitroomhq/postiz-app.
