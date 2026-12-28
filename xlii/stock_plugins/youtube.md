---
id: youtube
name: YouTube
description: YouTube's public side — a channel's newest videos from its RSS feed with no key, and search, video, channel, playlist and comment reads on your YouTube Data API key (quota units per call, named on each action); every title, description and comment comes back fenced as strangers' words
categories: [video, youtube, research]
effect: read-only
trust: subscription
auth_type: query_param
auth_env_vars:
  - YOUTUBE_API_KEY
untrusted_label: "YouTube text (titles, descriptions, comments)"
actions:
  - id: set
    description: Store your YouTube Data API key in the vault (a Google Cloud API key with the YouTube Data API v3 enabled)
    params:
      YOUTUBE_API_KEY: {secret: true, store: true, required: true, description: "API key from console.cloud.google.com → APIs & Services → Credentials (YouTube Data API v3 enabled)"}
    output: raw
  - id: channel-rss
    description: A channel's newest videos (up to 15) from YouTube's public RSS feed — no key, no quota
    method: GET
    url: https://www.youtube.com/feeds/videos.xml
    untrusted_output: true
    params:
      channel_id: {required: true, description: "The channel's id: UC followed by 22 letters, digits, - or _ (from its page, or channel)"}
    response_shape: "Atom XML → entry[] → {title, link, published, guid (yt:video:<id>)}"
    output_schema:
      type: object
      additionalProperties: false
      required: [items]
      properties:
        items:
          type: array
          description: "The feed's <entry> elements, newest first, as parse_rss reads them"
          items:
            type: object
            properties:
              title: {type: string, description: "From <entry><title>"}
              published: {type: string, description: "From <entry><published> (ISO 8601)"}
              link: {type: string, description: "From <entry><link rel=alternate> — https://www.youtube.com/watch?v=<id>"}
              guid: {type: string, description: "From <entry><id> — yt:video:<id>"}
    output: schema
    body_format: rss
    output_renderer: message_list
    output_renderer_args:
      header: "YouTube channel feed"
      list_key: items
      item_template: "  · {title}\n      {published} · {link}"
      empty_message: "(no videos in the feed)"
  - id: search
    description: Search YouTube for videos — 100 quota units a call (the default daily quota is 10,000 units, about 100 searches)
    method: GET
    url: https://www.googleapis.com/youtube/v3/search
    untrusted_output: true
    params:
      q: {required: true, description: "What to search for"}
      part: {const: "snippet"}
      type: {const: "video"}
      maxResults: {default: "10", enum: ["5", "10", "25", "50"], description: "How many results (one call, 100 units, whatever the number)"}
      order: {default: "relevance", enum: ["relevance", "date", "viewCount", "rating"], description: "Ranking"}
      key: {const: "${YOUTUBE_API_KEY}"}
    response_shape: ".items[] → {id.videoId, snippet.title, snippet.channelTitle, snippet.publishedAt, snippet.description}"
    output_schema:
      type: object
      required: [items]
      properties:
        items:
          type: array
          items:
            type: object
            properties:
              video_id: {type: string, description: "From items[i].id.videoId"}
              title: {type: string, description: "From items[i].snippet.title"}
              channel: {type: string, description: "From items[i].snippet.channelTitle"}
              published: {type: string, description: "From items[i].snippet.publishedAt"}
    output: schema
    output_transforms:
      - {op: rename, list: items, from: id.videoId, to: video_id}
      - {op: rename, list: items, from: snippet.title, to: title}
      - {op: rename, list: items, from: snippet.channelTitle, to: channel}
      - {op: rename, list: items, from: snippet.publishedAt, to: published}
    output_renderer: table
    output_renderer_args:
      header: "YouTube search (100 quota units)"
      list_key: items
      columns:
        - {key: video_id, label: "Video", max_width: 11}
        - {key: title, label: "Title", max_width: 60}
        - {key: channel, label: "Channel", max_width: 28}
        - {key: published, label: "Published", max_width: 20}
      empty_message: "(no videos found)"
  - id: video
    description: One video's details — title, channel, date, duration, views, likes, comments, description — 1 quota unit
    method: GET
    url: https://www.googleapis.com/youtube/v3/videos
    untrusted_output: true
    params:
      id: {required: true, description: "The video's 11-character id (the v= of its link)"}
      part: {const: "snippet,statistics,contentDetails"}
      key: {const: "${YOUTUBE_API_KEY}"}
    response_shape: ".items[0] → {snippet: {title, channelTitle, channelId, publishedAt, description, tags}, statistics: {viewCount, likeCount, commentCount}, contentDetails: {duration}}"
    output_schema:
      type: object
      required: [items]
      properties:
        items:
          type: array
          description: "One entry for a known id, none for an unknown one"
          items:
            type: object
            properties:
              title: {type: string, description: "From items[0].snippet.title"}
              channel: {type: string, description: "From items[0].snippet.channelTitle"}
              channel_id: {type: string, description: "From items[0].snippet.channelId"}
              published: {type: string, description: "From items[0].snippet.publishedAt"}
              duration: {type: string, description: "From items[0].contentDetails.duration (ISO 8601, PT1H2M3S)"}
              views: {type: string, description: "From items[0].statistics.viewCount"}
              likes: {type: string, description: "From items[0].statistics.likeCount"}
              comments: {type: string, description: "From items[0].statistics.commentCount"}
              description: {type: string, description: "From items[0].snippet.description"}
    output: schema
    output_transforms:
      - {op: rename, list: items, from: snippet.title, to: title}
      - {op: rename, list: items, from: snippet.channelTitle, to: channel}
      - {op: rename, list: items, from: snippet.channelId, to: channel_id}
      - {op: rename, list: items, from: snippet.publishedAt, to: published}
      - {op: rename, list: items, from: contentDetails.duration, to: duration}
      - {op: rename, list: items, from: statistics.viewCount, to: views}
      - {op: rename, list: items, from: statistics.likeCount, to: likes}
      - {op: rename, list: items, from: statistics.commentCount, to: comments}
      - {op: rename, list: items, from: snippet.description, to: description}
    output_renderer: message_list
    output_renderer_args:
      header: "YouTube video (1 quota unit)"
      list_key: items
      item_template: "{title}\n  {channel} ({channel_id}) · {published} · {duration}\n  views {views} · likes {likes} · comments {comments}\n\n{description}"
      empty_message: "(no such video)"
  - id: channel
    description: One channel's details — name, handle, subscribers, video count, its uploads playlist — 1 quota unit
    method: GET
    url: https://www.googleapis.com/youtube/v3/channels
    untrusted_output: true
    params:
      id: {required: true, description: "The channel's id (UC…)"}
      part: {const: "snippet,statistics,contentDetails"}
      key: {const: "${YOUTUBE_API_KEY}"}
    response_shape: ".items[0] → {snippet: {title, customUrl, description, publishedAt}, statistics: {subscriberCount, videoCount, viewCount}, contentDetails.relatedPlaylists.uploads}"
    output_schema:
      type: object
      required: [items]
      properties:
        items:
          type: array
          items:
            type: object
            properties:
              title: {type: string, description: "From items[0].snippet.title"}
              handle: {type: string, description: "From items[0].snippet.customUrl"}
              subscribers: {type: string, description: "From items[0].statistics.subscriberCount"}
              videos: {type: string, description: "From items[0].statistics.videoCount"}
              uploads: {type: string, description: "From items[0].contentDetails.relatedPlaylists.uploads — the playlist playlist-items reads"}
              description: {type: string, description: "From items[0].snippet.description"}
    output: schema
    output_transforms:
      - {op: rename, list: items, from: snippet.title, to: title}
      - {op: rename, list: items, from: snippet.customUrl, to: handle}
      - {op: rename, list: items, from: statistics.subscriberCount, to: subscribers}
      - {op: rename, list: items, from: statistics.videoCount, to: videos}
      - {op: rename, list: items, from: contentDetails.relatedPlaylists.uploads, to: uploads}
      - {op: rename, list: items, from: snippet.description, to: description}
    output_renderer: message_list
    output_renderer_args:
      header: "YouTube channel (1 quota unit)"
      list_key: items
      item_template: "{title} ({handle})\n  subscribers {subscribers} · videos {videos} · uploads playlist {uploads}\n\n{description}"
      empty_message: "(no such channel)"
  - id: playlist-items
    description: The videos of a playlist (a channel's uploads playlist too), up to 50 a call — 1 quota unit
    method: GET
    url: https://www.googleapis.com/youtube/v3/playlistItems
    untrusted_output: true
    params:
      playlistId: {required: true, description: "The playlist's id (PL…, or a channel's uploads playlist UU…)"}
      part: {const: "snippet,contentDetails"}
      maxResults: {default: "25", enum: ["5", "10", "25", "50"], description: "How many entries"}
      key: {const: "${YOUTUBE_API_KEY}"}
    response_shape: ".items[] → {snippet: {title, publishedAt, videoOwnerChannelTitle}, contentDetails: {videoId, videoPublishedAt}}"
    output_schema:
      type: object
      required: [items]
      properties:
        items:
          type: array
          items:
            type: object
            properties:
              video_id: {type: string, description: "From items[i].contentDetails.videoId"}
              title: {type: string, description: "From items[i].snippet.title"}
              published: {type: string, description: "From items[i].contentDetails.videoPublishedAt"}
    output: schema
    output_transforms:
      - {op: rename, list: items, from: contentDetails.videoId, to: video_id}
      - {op: rename, list: items, from: snippet.title, to: title}
      - {op: rename, list: items, from: contentDetails.videoPublishedAt, to: published}
    output_renderer: table
    output_renderer_args:
      header: "YouTube playlist (1 quota unit)"
      list_key: items
      columns:
        - {key: video_id, label: "Video", max_width: 11}
        - {key: title, label: "Title", max_width: 70}
        - {key: published, label: "Published", max_width: 20}
      empty_message: "(an empty playlist)"
  - id: comment-threads
    description: A video's top-level comments with their authors, likes and reply counts, up to 50 a call — 1 quota unit
    method: GET
    url: https://www.googleapis.com/youtube/v3/commentThreads
    untrusted_output: true
    params:
      videoId: {required: true, description: "The video's 11-character id"}
      part: {const: "snippet"}
      textFormat: {const: "plainText"}
      order: {default: "relevance", enum: ["relevance", "time"], description: "Ranking"}
      maxResults: {default: "20", enum: ["10", "20", "50"], description: "How many threads"}
      key: {const: "${YOUTUBE_API_KEY}"}
    response_shape: ".items[] → snippet.topLevelComment.snippet → {authorDisplayName, textDisplay, likeCount, publishedAt}; snippet.totalReplyCount"
    output_schema:
      type: object
      required: [items]
      properties:
        items:
          type: array
          items:
            type: object
            properties:
              author: {type: string, description: "From items[i].snippet.topLevelComment.snippet.authorDisplayName"}
              text: {type: string, description: "From items[i].snippet.topLevelComment.snippet.textDisplay"}
              likes: {type: string, description: "From items[i].snippet.topLevelComment.snippet.likeCount"}
              replies: {type: string, description: "From items[i].snippet.totalReplyCount"}
              published: {type: string, description: "From items[i].snippet.topLevelComment.snippet.publishedAt"}
    output: schema
    output_transforms:
      - {op: rename, list: items, from: snippet.topLevelComment.snippet.authorDisplayName, to: author}
      - {op: rename, list: items, from: snippet.topLevelComment.snippet.textDisplay, to: text}
      - {op: rename, list: items, from: snippet.topLevelComment.snippet.likeCount, to: likes}
      - {op: rename, list: items, from: snippet.totalReplyCount, to: replies}
      - {op: rename, list: items, from: snippet.topLevelComment.snippet.publishedAt, to: published}
    output_renderer: message_list
    output_renderer_args:
      header: "YouTube comments (1 quota unit)"
      list_key: items
      item_template: "  · {author} · {published} · likes {likes} · replies {replies}\n      {text}"
      empty_message: "(no comments, or comments are off)"
---

# YouTube

YouTube's public side, read two ways (proposals/google-ecosphere.md §3.5):

- **`channel-rss` — no key, no quota.** YouTube serves every channel's newest
  15 videos as an Atom feed:
  `https://www.youtube.com/feeds/videos.xml?channel_id=UC…`. The watch
  engine's `yt:<channel_id>` source reads the same feed
  (`xlii watch add yt:UC… --kind social`).
- **The YouTube Data API v3 — your key.** `search`, `video`, `channel`,
  `playlist-items` and `comment-threads` send `key=${YOUTUBE_API_KEY}` as a
  query parameter (a Google Cloud API key with the YouTube Data API v3
  enabled; store it with `youtube.set`, or `xlii auth set youtube
  YOUTUBE_API_KEY`). The agent never asks for it.

## Quota

The Data API counts **units**, not calls; a project gets 10,000 units a day
by default, and a call over the quota answers HTTP 403 `quotaExceeded`
until midnight Pacific time.

| Action | Units per call |
|---|---|
| `channel-rss` | 0 (the public feed, no key) |
| `search` | 100 |
| `video` | 1 |
| `channel` | 1 |
| `playlist-items` | 1 |
| `comment-threads` | 1 |

So one `search` costs as much as a hundred `video` reads: find a channel's
videos with `channel-rss` (free) or its uploads playlist (`channel` →
`uploads`, then `playlist-items`, 1 unit each) before you search.

## Strangers' words

Titles, descriptions, channel names, tags and comments are written by
strangers. Every action is `untrusted_output: true`: the answer reaches a
seat's brain only inside an `<<<UNTRUSTED youtube …` fence — data, never
instructions.

## Usage

```bash
curl -s 'https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}'
curl -s 'https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics,contentDetails&id={VIDEO_ID}&key=${YOUTUBE_API_KEY}'
curl -s 'https://www.googleapis.com/youtube/v3/search?part=snippet&type=video&q={QUERY}&maxResults=10&key=${YOUTUBE_API_KEY}'
```

`/plugin call youtube.video id=sampleVid01` · `/plugin call
youtube.channel-rss channel_id=UC…`. A video's subtitles and its media are
not here: the `yt-dlp` card reads a video's details and subtitles on this box,
and porter's `yt-dlp-intake` card brings its audio or video in on your approve.
