---
id: soundcloud
name: SoundCloud
description: Keyless read-only inspection of public SoundCloud track, mix, and playlist links via SoundCloud's oEmbed endpoint (title, uploader, description, and artwork); every answer comes back fenced as strangers' words
categories: [media, audio, music, discovery]
effect: read-only
trust: subscription
auth_type: none
auth_env_vars: []
untrusted_label: "SoundCloud oEmbed metadata (titles, uploader names, descriptions)"
actions:
  - id: oembed
    description: Inspect a public SoundCloud track, DJ mix, or playlist URL — returns title, author name, author URL, description, and thumbnail URL without downloading audio
    method: GET
    url: https://soundcloud.com/oembed
    untrusted_output: true
    headers:
      User-Agent: "xlii/1.0 (https://xlii.computer)"
      Accept: "application/json"
    params:
      url: {required: true, description: "Public SoundCloud track, set, or user URL (https://soundcloud.com/...)"}
      format: {const: "json"}
    response_shape: "{title, author_name, author_url, description, thumbnail_url, provider_name}"
    output_schema:
      type: object
      additionalProperties: false
      required: [title, author_name]
      properties:
        title: {type: string, description: "Track, mix, or playlist title"}
        author_name: {type: string, description: "Uploader / artist name"}
        author_url: {type: string, description: "Uploader profile URL"}
        description: {type: string, description: "Track or mix description / notes"}
        thumbnail_url: {type: string, description: "Cover art URL"}
    output: schema
    output_renderer: text_template
    output_renderer_args:
      template: |-
        {title}
          by:    {author_name} ({author_url})
          notes: {description}
          art:   {thumbnail_url}
---

# SoundCloud

Keyless read-only inspection of public SoundCloud links using SoundCloud's
official oEmbed endpoint (`soundcloud.com/oembed`).

```
/plugin subscribe soundcloud
/plugin call soundcloud.oembed url=https://soundcloud.com/<artist>/<track>
```

This card only reads public track/mix metadata — it never downloads audio or
authenticates. Every field arrives fenced as strangers' words.
