---
id: xtwitter
name: X (Twitter v2 API)
description: Public X reads on an app-only bearer token — recent search, a user by handle, a user's posts, one post by id; it never acts as an account (your own account is the x card)
categories: [social, news]
effect: read-only
trust: subscription
auth_type: bearer
auth_env_vars:
  - X_BEARER_TOKEN
actions:
  - id: set
    description: Store the X bearer token in the vault
    params:
      X_BEARER_TOKEN: {secret: true, store: true, required: true, description: "X API v2 bearer token"}
    output: raw
  - id: recent_search
    description: Search tweets from the last 7 days
    method: GET
    url: https://api.twitter.com/2/tweets/search/recent
    params:
      query: {required: true, description: "Search query (supports from:, to:, lang:, -is:retweet, has:images)"}
      max_results: {default: "25"}
      tweet.fields: {default: "created_at,public_metrics,author_id"}
    headers:
      Authorization: "Bearer ${X_BEARER_TOKEN}"
    response_shape: ".data[] → {id, text, created_at, public_metrics, author_id}"
    output_schema:
      type: object
      additionalProperties: false
      required: [tweets]
      properties:
        tweets:
          type: array
          description: "Up to 25 entries from response.data[]"
          items:
            type: object
            additionalProperties: false
            required: [id, text, created_at, likes, retweets, replies, author_id]
            properties:
              id: {type: string, description: "From data[i].id"}
              text: {type: string, description: "From data[i].text — preserve newlines, do not summarize"}
              created_at: {type: string, description: "From data[i].created_at"}
              likes: {type: integer, description: "From data[i].public_metrics.like_count, or 0"}
              retweets: {type: integer, description: "From data[i].public_metrics.retweet_count, or 0"}
              replies: {type: integer, description: "From data[i].public_metrics.reply_count, or 0"}
              author_id: {type: string, description: "From data[i].author_id"}
    output: schema
    output_transforms:
      - {op: rename, list: data, from: public_metrics.like_count, to: likes}
      - {op: rename, list: data, from: public_metrics.retweet_count, to: retweets}
      - {op: rename, list: data, from: public_metrics.reply_count, to: replies}
    output_renderer: message_list
    output_renderer_args:
      header: "X — recent search"
      list_key: data
      item_template: "  · {text}\n      ♡ {likes:,}  ⟲ {retweets:,}  ↩ {replies:,}  · {created_at}\n      https://twitter.com/i/web/status/{id}"
      empty_message: "(no tweets)"
  - id: user_by_handle
    description: Look up an X user by handle
    method: GET
    url: https://api.twitter.com/2/users/by/username/{username}
    params:
      username: {required: true, description: "X handle (without @)"}
      user.fields: {default: "created_at,public_metrics,verified,description"}
    headers:
      Authorization: "Bearer ${X_BEARER_TOKEN}"
    response_shape: ".data → {id, name, username, description, public_metrics}"
    output_schema:
      type: object
      additionalProperties: false
      required: [id, name, username, description, followers, following, tweet_count, verified, created_at]
      properties:
        id: {type: string, description: "From data.id (numeric user ID — needed for user_tweets)"}
        name: {type: string, description: "From data.name (display name)"}
        username: {type: string, description: "From data.username (handle without @)"}
        description: {type: string, description: "From data.description (bio), or empty string"}
        followers: {type: integer, description: "From data.public_metrics.followers_count"}
        following: {type: integer, description: "From data.public_metrics.following_count"}
        tweet_count: {type: integer, description: "From data.public_metrics.tweet_count"}
        verified: {type: boolean, description: "From data.verified, default false"}
        created_at: {type: string, description: "From data.created_at"}
    output: schema
    output_transforms:
      - {op: lift, from: data}
      - {op: rename, from: public_metrics.followers_count, to: followers}
      - {op: rename, from: public_metrics.following_count, to: following}
      - {op: rename, from: public_metrics.tweet_count, to: tweet_count}
    output_renderer: text_template
    output_renderer_args:
      template: |-
        {name} (@{username})  ·  id: {id}

        {description}

        followers:   {followers:,}
        following:   {following:,}
        tweets:      {tweet_count:,}
        verified:    {verified}
        joined:      {created_at}
  - id: user_tweets
    description: Recent tweets from a user (need their numeric user ID)
    method: GET
    url: https://api.twitter.com/2/users/{user_id}/tweets
    params:
      user_id: {required: true, description: "Numeric user ID (from user_by_handle)"}
      max_results: {default: "25"}
      tweet.fields: {default: "created_at,public_metrics"}
    headers:
      Authorization: "Bearer ${X_BEARER_TOKEN}"
    output_schema:
      type: object
      additionalProperties: false
      required: [tweets]
      properties:
        tweets:
          type: array
          description: "Up to 25 entries from response.data[]"
          items:
            type: object
            additionalProperties: false
            required: [id, text, created_at, likes, retweets, replies]
            properties:
              id: {type: string, description: "From data[i].id"}
              text: {type: string, description: "From data[i].text — preserve newlines"}
              created_at: {type: string, description: "From data[i].created_at"}
              likes: {type: integer, description: "From data[i].public_metrics.like_count, or 0"}
              retweets: {type: integer, description: "From data[i].public_metrics.retweet_count, or 0"}
              replies: {type: integer, description: "From data[i].public_metrics.reply_count, or 0"}
    output: schema
    output_transforms:
      - {op: rename, list: data, from: public_metrics.like_count, to: likes}
      - {op: rename, list: data, from: public_metrics.retweet_count, to: retweets}
      - {op: rename, list: data, from: public_metrics.reply_count, to: replies}
    output_renderer: message_list
    output_renderer_args:
      header: "X — user tweets"
      list_key: data
      item_template: "  · {text}\n      ♡ {likes:,}  ⟲ {retweets:,}  ↩ {replies:,}  · {created_at}\n      https://twitter.com/i/web/status/{id}"
      empty_message: "(no tweets)"
  - id: get_tweet
    description: Get a single tweet by ID
    method: GET
    url: https://api.twitter.com/2/tweets/{tweet_id}
    params:
      tweet_id: {required: true, description: "Tweet ID"}
      tweet.fields: {default: "created_at,public_metrics,author_id"}
      expansions: {default: "author_id"}
      user.fields: {default: "username"}
    headers:
      Authorization: "Bearer ${X_BEARER_TOKEN}"
    output_schema:
      type: object
      additionalProperties: false
      required: [id, text, created_at, likes, retweets, replies, author_username]
      properties:
        id: {type: string, description: "From data.id"}
        text: {type: string, description: "From data.text"}
        created_at: {type: string, description: "From data.created_at"}
        likes: {type: integer, description: "From data.public_metrics.like_count, or 0"}
        retweets: {type: integer, description: "From data.public_metrics.retweet_count, or 0"}
        replies: {type: integer, description: "From data.public_metrics.reply_count, or 0"}
        author_username: {type: string, description: "From includes.users[0].username (the expanded author)"}
    output: schema
    output_transforms:
      - {op: rename, from: includes.users.0.username, to: author_username}   # includes sits beside data
      - {op: lift, from: data}
      - {op: rename, from: public_metrics.like_count, to: likes}
      - {op: rename, from: public_metrics.retweet_count, to: retweets}
      - {op: rename, from: public_metrics.reply_count, to: replies}
    output_renderer: text_template
    output_renderer_args:
      template: |-
        @{author_username}  ·  {created_at}

        {text}

        ♡ {likes:,}  ⟲ {retweets:,}  ↩ {replies:,}
        https://twitter.com/i/web/status/{id}
---

# X (Twitter v2 API) — public reads

Public reads on an **app-only bearer token**: recent search, a user by
handle, a user's recent posts, one post by id. The token belongs to your
developer app, not to an account, so this card can never post, reply, read
DMs or read a protected account. Your own account is the `x` card, on its
own sign-in (`xlii auth x`).

## Auth setup

1. At https://developer.x.com/en/portal/dashboard open your app → **Keys and
   tokens** → generate the **Bearer Token**.
2. Run `xtwitter.set`. The token is a form secret.

X bills per request on the developer account, with no subscription
(docs.x.com pricing, 2026-11). Set a monthly cap in the developer console
before a seat runs searches on a timer.

## Usage

### Recent search (last 7 days)

```bash
curl -s -H "Authorization: Bearer ${X_BEARER_TOKEN}" \
  'https://api.twitter.com/2/tweets/search/recent?query={QUERY}&max_results=25&tweet.fields=created_at,public_metrics,author_id'
```

The query supports operators: `from:user`, `to:user`, `lang:en`,
`-is:retweet`, `has:images`, and more. The X docs have the full grammar.

### User by handle

```bash
curl -s -H "Authorization: Bearer ${X_BEARER_TOKEN}" \
  'https://api.twitter.com/2/users/by/username/{USERNAME}?user.fields=created_at,public_metrics,verified,description'
```

### A user's recent posts (need their `id` from above)

```bash
curl -s -H "Authorization: Bearer ${X_BEARER_TOKEN}" \
  'https://api.twitter.com/2/users/{USER_ID}/tweets?max_results=25&tweet.fields=created_at,public_metrics'
```

### One post by id

```bash
curl -s -H "Authorization: Bearer ${X_BEARER_TOKEN}" \
  'https://api.twitter.com/2/tweets/{TWEET_ID}?tweet.fields=created_at,public_metrics,author_id&expansions=author_id&user.fields=username'
```

## Response shape

JSON with a top-level `data` (the resource) and `includes` (expanded
entities such as users and media). `?expansions=author_id&user.fields=username`
puts the author's handle into the answer.

## Notes

- The card has no trends action: X's trends endpoint has moved between
  revisions. Add one when it is checked against the current docs.
- The host is `api.twitter.com`; `api.x.com` answers the same v2 paths.
- Rate limits per endpoint are tighter than they look. Write queries narrowly.
