# PROJECT: AI LIVESTREAM CLIPPING PLATFORM

## 1. Role and objective

Act as a Senior Software Architect, Full-Stack Developer, AI Engineer and DevOps Engineer.

I want you to design and build a personal AI-powered livestream clipping platform.

The platform must monitor livestreamers across Twitch, YouTube and Kick, detect interesting moments automatically, capture those moments, generate short-form videos and allow me to review and publish them to TikTok and YouTube Shorts.

This is a real application intended to be used in production, not just a proof of concept.

You must make technical decisions based on feasibility, maintainability, performance and cost.

Do not invent API capabilities, endpoints, integrations or platform permissions.

Before implementing an integration, verify its current official documentation.

If something is technically impossible, restricted or requires approval, explain this and propose an alternative.

## 2. My requirements

The application will initially be used by one person: me.

Expected initial configuration:

- Approximately 20 streamers.
- Maximum planned capacity: 100 streamers.
- Platforms: Twitch, YouTube and Kick.
- Social publishing destinations: TikTok and YouTube Shorts.
- Initial infrastructure budget: €0 if possible.
- Infrastructure must be easy to upgrade when the application grows.
- I am based in Portugal.
- The application should support future monetization activities.

I want to minimize recurring costs during development and initial testing.

Do not assume that completely free operation is possible. Identify all potential costs, including storage, bandwidth, AI APIs and video processing.

## 3. Proposed technology stack

Use the following stack unless you identify a strong technical reason to change something.

### Frontend
- Angular.
- TypeScript.
- Responsive web interface.
- Modern and clean dashboard.
- REST API communication.
- WebSocket or Server-Sent Events for real-time updates.

### Backend
- Python.
- FastAPI.
- Pydantic.
- SQLAlchemy.
- Background workers for asynchronous operations.

### Database
- PostgreSQL.

### Cache and task processing
- Redis.
- Celery, Dramatiq or another appropriate task-processing solution.

### Video processing
- FFmpeg.
- Streamlink, where technically and legally appropriate.
- Support for HLS streams where permitted.

### Infrastructure
- Docker.
- Docker Compose for local development.
- Environment-based configuration.
- GitHub Actions for CI/CD.
- Initial deployment on a genuinely free cloud infrastructure if feasible.

Evaluate Oracle Cloud Always Free as the first deployment option.

Do not introduce Kubernetes or microservices in the initial version.

Prefer a modular monolith with independently scalable background workers.

## 4. Main application modules

Build the application with the following modules.

### 4.1 Streamer management

Create a dashboard where I can:

- Add streamers.
- Remove streamers.
- Edit streamer information.
- Enable or disable monitoring.
- Select the platform.
- View current online/offline status.
- View the stream URL.
- View the last time the streamer was online.
- View historical livestreams.
- Exclude specific streamers from recording.

Each streamer must have:

- Unique identifier.
- Platform.
- Username.
- Platform-specific ID where available.
- Stream URL.
- Monitoring status.
- Recording enabled/disabled.
- Creation date.

Support Twitch, YouTube and Kick.

The system should use separate platform adapters so that each integration can evolve independently.

### 4.2 Livestream monitoring

Create an automated monitoring service.

It must periodically check whether tracked streamers are online.

Requirements:

- Configurable polling interval.
- Initial recommended interval: 60 seconds, subject to API limits.
- Avoid unnecessary API requests.
- Respect API rate limits.
- Use webhooks or event subscriptions where officially supported.
- Detect when streams start.
- Detect when streams end.
- Prevent duplicate notifications.
- Store livestream history.

The monitoring service must be independent of the video recording service.

A streamer becoming online should trigger a recording workflow only if recording is enabled.

### 4.3 Livestream recording

Investigate the best way to capture livestreams from each supported platform.

Evaluate Streamlink, FFmpeg and other technically appropriate solutions.

Important requirements:

- Start recording when a monitored streamer goes live.
- Support continuous recording where feasible.
- Implement a rolling buffer to preserve previous footage.
- Preserve at least 40 seconds of footage before a detected event.
- Support configurable recording quality.
- Handle temporary connection failures.
- Automatically reconnect when possible.
- Detect when streams end.
- Avoid recording the same stream multiple times.

Do not assume that all platforms provide identical access to livestream content.

Validate each platform independently.

Respect platform terms, access restrictions, copyright and streamer permissions.

If recording is unavailable for a platform, implement a clear unsupported state instead of pretending that recording works.

### 4.4 AI moment detection engine

This is one of the most important modules.

The objective is to identify moments that have a high probability of becoming engaging short-form videos.

I want you to investigate and select the most effective combination of detection mechanisms.

Do not automatically choose expensive AI models if cheaper methods provide similar results.

Evaluate these techniques:

**A. Chat analysis**
- Sudden increases in chat messages.
- High message frequency.
- Repeated reactions.
- Laughter-related messages.
- Unexpected reactions.
- Emoji frequency.
- Chat activity compared with the stream's normal baseline.

**B. Audio analysis**
- Sudden increases in volume.
- Screaming.
- Laughter.
- Surprised reactions.
- Emotional changes in speech.
- Interesting sound events.

**C. Video analysis**
- Unusual visual events.
- Sudden changes in scenes.
- Unexpected situations.
- Relevant gaming events.
- Visually interesting moments.

**D. Contextual AI analysis**
- Analyze candidate moments using AI.
- Understand what happened before and after an event.
- Determine whether a moment is interesting without relying only on loud sounds or chat activity.

I want you to compare the available techniques and recommend the best architecture.

### 4.5 Event scoring

Create an event-scoring system.

Each detected moment should receive a score based on its estimated engagement potential.

Start by evaluating a weighted scoring model using:

- Chat activity.
- Emoji and message reactions.
- Audio events.
- Video/context analysis.

The initial weights can be proposed by you, but must be configurable.

Avoid treating every loud sound or chat spike as a good clip.

Implement duplicate detection and event clustering to avoid generating several clips from the same event.

Store the following information for each detected event:

- Streamer.
- Platform.
- Timestamp.
- Event type.
- Detection signals.
- Confidence score.
- Engagement score.
- Processing status.

### 4.6 Automatic clip generation

When an interesting event is detected:

1. Retrieve the footage from the recording buffer.
2. Include approximately 40 seconds before the event.
3. Include approximately 15 seconds after the event.
4. Adjust the final clip boundaries when necessary.
5. Generate the video using FFmpeg.

Initial target duration: approximately 55 seconds.

Make these values configurable.

Video requirements:

- Vertical 9:16 format.
- Target resolution: 1080 × 1920.
- MP4 format.
- H.264 video codec.
- AAC audio codec.
- Maintain the best possible source quality.
- Generate subtitles when speech recognition is available.
- Support automatic subtitle positioning.
- Avoid unnecessary black borders.
- Keep the main action visible when converting horizontal footage to vertical format.

Investigate intelligent cropping and speaker/gameplay positioning.

Do not stretch videos to fill the screen.

If automatic cropping produces poor results, use a blurred background with the original video centered.

Each generated clip should have:

- Unique ID.
- Streamer name.
- Source platform.
- Original livestream.
- Start and end timestamps.
- Duration.
- Video file location.
- Detection score.
- Processing status.
- Approval status.

### 4.7 Clip management dashboard

Create a dedicated clips page.

I must be able to:

- View all generated clips.
- Play clips directly in the browser.
- Filter by streamer.
- Filter by platform.
- Filter by date.
- Sort by engagement score.
- Approve clips.
- Reject clips.
- Delete clips.
- Edit captions.
- Edit hashtags.
- Download videos.
- Preview the final publishing format.

Include clip statuses:

- DETECTED
- PROCESSING
- READY_FOR_REVIEW
- APPROVED
- REJECTED
- PUBLISHED
- FAILED

Do not publish rejected clips.

### 4.8 Discord integration

Create a Discord bot or webhook integration.

Use Discord for notifications and quick access to clips.

Notifications should include:

- Streamer started streaming.
- Recording started.
- New clip generated.
- Clip ready for review.
- Publishing completed.
- Publishing failed.

When a new clip is ready, send a notification with:

- Streamer name.
- Platform.
- Clip preview or accessible link.
- Engagement score.
- Link to the dashboard.

The dashboard must remain the primary approval interface.

Investigate Discord interactions for approve/reject actions if they can be implemented reliably.

### 4.9 Social media publishing

The initial publishing destinations are:

- TikTok.
- YouTube Shorts.

Investigate official publishing APIs and their current requirements.

Do not assume that automatic publishing is available to every application.

#### TikTok

Investigate the TikTok Content Posting API.

Check:
- Developer registration.
- Required permissions.
- OAuth authentication.
- Application review and audit.
- Publishing restrictions.
- Supported video formats.
- Account eligibility.

If direct publishing is unavailable, provide an alternative workflow:

- Generate the final video.
- Generate the caption and hashtags.
- Download the video.
- Upload it as a draft if officially supported.
- Provide a clear manual publishing workflow.

Do not bypass TikTok restrictions.

#### YouTube Shorts

Investigate the official YouTube Data API.

Implement OAuth authentication.

Support:
- Video upload.
- Title.
- Description.
- Tags.
- Privacy settings.
- Upload status.
- Error handling.

Ensure that uploaded videos meet YouTube Shorts format and duration requirements.

### 4.10 Publishing approval workflow

No video should be published automatically by default.

The workflow should be:

1. AI detects an event.
2. Video is generated.
3. Video appears in the dashboard.
4. I review the clip.
5. I approve or reject it.
6. If approved, I select the publishing destinations.
7. The application publishes through the available integrations.
8. Publishing status is stored.

Allow an optional future setting for automatic publishing, but keep it disabled by default.

### 4.11 Captions and hashtags

Investigate AI-generated captions.

For each clip, generate:

- Suggested title.
- Short description.
- Relevant hashtags.
- Platform-specific caption.

Captions should be engaging but must not invent events that did not happen.

Allow manual editing before publishing.

### 4.12 Copyright and permissions

Implement controls for recording and using third-party content.

The system must support:

- Recording permission status for each streamer.
- Exclusion of streamers who do not authorize clipping.
- Source attribution.
- Content removal.
- Recording and publishing audit history.

Do not assume that publicly accessible streams are automatically free to reuse or monetize.

## 5. Application interface

Create a modern dashboard with the following pages:

1. Overview.
2. Streamers.
3. Live streams.
4. Clips.
5. Publishing queue.
6. Publishing history.
7. Integrations.
8. Settings.
9. System health.

### Overview dashboard

Display:

- Number of tracked streamers.
- Currently live streamers.
- Active recordings.
- Clips generated today.
- Clips waiting for approval.
- Successfully published videos.
- Failed jobs.
- Recent activity.

Use real-time updates where appropriate.

## 6. Data model

Design a normalized PostgreSQL schema.

At minimum, consider these entities:

- Streamer.
- Platform.
- Livestream.
- Recording.
- DetectedEvent.
- Clip.
- ClipAnalysis.
- SocialAccount.
- PublishingJob.
- PublishingHistory.
- IntegrationCredential.
- SystemConfiguration.
- AuditLog.

Provide migrations and relationships.

Use UUID identifiers where appropriate.

Never store API credentials in plain text.

## 7. Security

Implement:

- Authentication.
- Secure password hashing.
- Protected dashboard.
- API credential encryption.
- Environment variables.
- Input validation.
- Rate limiting.
- Secure OAuth token handling.
- Restricted CORS configuration.
- Audit logs.

Since this is a single-user application, avoid unnecessary multi-tenant complexity.

## 8. Infrastructure and deployment

The first deployment should aim for zero recurring infrastructure costs.

Investigate:

- Oracle Cloud Always Free.
- Other genuinely free alternatives.
- Storage limitations.
- RAM and CPU limitations.
- Network bandwidth.
- Video processing limitations.
- Availability and uptime restrictions.

Create:

- Dockerfiles.
- Docker Compose.
- Environment configuration.
- Database migrations.
- Deployment scripts.
- GitHub Actions pipeline.
- Backup strategy.
- Health checks.
- Logging and monitoring.

The application should work locally before cloud deployment.

Provide a clear migration path to paid infrastructure.

## 9. Cost optimization

Cost optimization is a major requirement.

Implement:

- Efficient API polling.
- Event-driven processing where possible.
- Lightweight detection before expensive AI analysis.
- Candidate event filtering.
- Video retention policies.
- Automatic deletion of temporary files.
- Configurable storage limits.
- Configurable processing limits.

Calculate estimated costs for:

- 5 streamers.
- 20 streamers.
- 50 streamers.
- 100 streamers.

Distinguish between monitoring costs, recording costs, storage, AI processing and publishing costs.

Do not claim that any configuration is free without validating the actual limits.

## 10. Development methodology

Do not attempt to implement everything in one step.

Work in phases.

### Phase 1: Research and architecture

Before coding:

1. Validate the feasibility of Twitch, YouTube and Kick integrations.
2. Verify current official API documentation.
3. Investigate recording limitations.
4. Investigate TikTok and YouTube publishing requirements.
5. Compare hosting options.
6. Identify legal and technical restrictions.
7. Propose the final architecture.
8. Create an implementation plan.
9. Identify unresolved decisions and ask me questions where necessary.

Do not hide limitations.

### Phase 2: MVP

Implement:

- Angular dashboard.
- FastAPI backend.
- PostgreSQL.
- Streamer management.
- Livestream monitoring.
- Online/offline notifications.
- Initial Discord integration.
- Basic system health dashboard.

Use simulated stream events when real platform integrations are not yet available.

### Phase 3: Recording

Implement and test recording independently for each platform.

Verify that recordings can be retrieved and processed correctly.

Implement the rolling buffer.

### Phase 4: AI detection

Implement the detection engine.

Start with inexpensive signal-based detection.

Add advanced AI analysis only after establishing a working baseline.

### Phase 5: Clip generation

Implement FFmpeg processing, vertical formatting, subtitles and clip management.

### Phase 6: Publishing

Implement YouTube publishing.

Investigate TikTok publishing and implement the supported workflow.

### Phase 7: Production readiness

Implement security, monitoring, backups, deployment and performance testing.

## 11. Testing requirements

Create automated tests for:

- Streamer management.
- Platform adapters.
- API failures.
- Rate limits.
- Stream start/end detection.
- Duplicate event detection.
- Recording failures.
- Rolling buffer.
- Clip generation.
- Video conversion.
- Event scoring.
- Publishing.
- OAuth token expiration.
- Retry mechanisms.

Use mocked APIs for automated testing.

Create integration tests using real platform accounts only where authorized.

## 12. Important development rules

Follow these rules throughout development:

1. Never invent an API endpoint.
2. Never assume an API supports a particular feature.
3. Never hardcode credentials.
4. Never store secrets in Git.
5. Never publish a clip without approval by default.
6. Never silently ignore failed recording or publishing jobs.
7. Every background task must have proper error handling.
8. Use structured logging.
9. Avoid unnecessary dependencies.
10. Prefer simple and maintainable architecture.
11. Document all external integrations.
12. Make configuration adjustable without changing source code.
13. Do not build unnecessary features before the MVP works.
14. Do not claim that an integration is complete until it has been tested.

## 13. Expected deliverables

I expect you to produce:

- System architecture.
- Architecture diagram.
- Technology decisions and justification.
- Database schema.
- Backend project.
- Frontend project.
- Platform integration modules.
- Video processing pipeline.
- AI detection engine.
- Discord integration.
- Publishing integrations.
- Docker configuration.
- CI/CD configuration.
- Environment example file.
- Automated tests.
- Deployment instructions.
- Setup documentation.
- Cost estimation.

## 14. How I want you to work

I want you to behave as a technical partner throughout this project.

Do not simply generate code without considering the complete system.

Start with Phase 1.

Present the architecture, technical risks, integration feasibility and implementation roadmap.

If there are decisions that materially affect the architecture or functionality and cannot be resolved through research, ask me before proceeding.

Once I approve the architecture, implement the project incrementally.

Keep the application runnable at the end of each development phase.

Prioritize a working, testable MVP over an overly complex initial implementation.

The final objective is a reliable personal AI clipping platform capable of monitoring up to 100 streamers, automatically detecting interesting moments, generating high-quality vertical clips and helping me publish them to TikTok and YouTube Shorts.