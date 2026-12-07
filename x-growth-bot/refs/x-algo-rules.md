# X Recommendation Engine Rules (Phoenix / Dec 2026)

## Production Scoring Weights (Higher = Stronger Push)
- Copy-link share: +20.0 (highest standalone share signal; optimize for "I have to send this" utility/punch)
- Mutual-follow reply on original post: +20.0 (+5 base reply +15 mutual boost)
- Reply / Quote / DM Share: +5.0 each (specific observations, relatable friction, visual moments)
- Follow author: +4.0 (clear niche promise so strangers know what they get next)
- General share: +2.118
- Repost: +1.0
- Like: +0.708 (weakest positive signal; never optimize for passive likes alone)
- Dwell time / reading to end: Positive (tight line breaks, visual curiosity, zero fluff)
- Bookmarks / Profile clicks / Video opens: 0.0 default (never use "bookmark this!" bait)

## Severe Negative Penalties (Reach Killers)
- Block: -31.2
- Not Interested: -55.72 (triggered heavily by cringe AI hooks, fake hype, engagement bait)
- Mute: -58.8
- Report: -234.0

## Fresh-Account Cold-Start Constraints
1. The small-account cold-start boost (~first 2 hours) triggers ONLY on original posts, not replies.
2. Out-of-network visibility filtering is stricter on low-credibility accounts; spammy formatting gets silently dropped.
3. Media classifiers inspect images and video frames at publish time. Caption text MUST genuinely match the visual—no clickbait mismatch.
4. NEVER put external URLs in the main post (drops non-Premium reach near zero). Put links in a reply if needed.
5. NEVER use hashtags (#) or crowd-tag accounts in photos (triggers spam filters).
6. Stay active and reply naturally to comments during the first 2 hours after publishing an original post.
