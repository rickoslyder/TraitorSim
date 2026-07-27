# **THE TRAITORS: WORLD BIBLE**
## **A Comprehensive Framework for LLM-Driven Reality TV Simulation**

***

## **Game Mechanics and Rulebook**

The executable mechanics authority is the versioned contract in
`src/traitorsim/rulesets/`. This section explains that contract for writers and
designers. It uses the following evidence order: official broadcaster material;
episode-level secondary records where broadcasters omit production details; then
project intent. Public explainers are not a complete production rulebook, so an
undocumented point remains qualified rather than being promoted to a universal rule.

### 1. Format invariants

- Contestants have hidden **Faithful** or **Traitor** roles. The number and identities
  of Traitors are not public contestant knowledge and may change through recruitment.
- Living Traitors know their living teammates and decide collaboratively in private.
  An ordinary murder target must be an alive Faithful. The outcome is discovered at
  the following breakfast.
- Missions collaboratively build the shared prize fund. A Traitor may perform poorly
  as a person, but role-conditioned mission sabotage is not a canonical objective.
- Public social play and Round Table deliberation precede private written ballots.
  Ballots are then revealed publicly and sequentially with explanations.
- An ordinary banishment normally reveals whether the banished contestant was a
  Faithful or Traitor. A Shield protects against its designated murder cycle, not
  against banishment; acquisition and visibility are versioned.
- Recruitment is a host/director-triggered alternative night path, not an automatic
  consequence of every Traitor banishment. Its offer type and accept/decline outcomes
  must be versioned.
- Arithmetic parity is strategic leverage, not a broadcast-format win event. A
  timeout cannot invent a winner. The winner is resolved only after a valid finale
  end condition: any remaining Traitor wins the fund; otherwise surviving Faithfuls
  share it.
- Public, individual-contestant, Traitor-team, host, and audience knowledge are
  separate views. Narrative convenience must not leak host/audience truth to players.

Official baseline: BBC, “How The Traitors works”
https://www.bbc.co.uk/programmes/articles/2xRtJpWRbKcwPdXs7bZnxxH/the-traitors-how-the-show-works
and Peacock, “The Traitors game rules”
https://www.peacocktv.com/blog/the-traitors-game-rules.

### 2. `uk_s3` annex (contract version 1.0.0)

**Identity, roster, and prize**

- This annex models UK civilian Series 3, not a timeless `UK` preset.
- The active roster is 22 contestants after the opening-train twist, which is modeled
  separately. This season has three initial Traitors; “exactly three” is not a global
  UK invariant.
- Currency is GBP. The prize starts no lower than £0 and has an advertised ceiling of
  £120,000. BBC Series 3 pack:
  https://www.bbc.co.uk/mediacentre/mediapacks/the-traitors-series-3-claudia-winkleman
- Opening/twist sequence evidence is episode-level and therefore secondary:
  https://en.wikipedia.org/wiki/The_Traitors_(British_TV_series)_series_3

**Opening and normal phase order**

- There is no Day-1 Round Table. The separately modeled train beat, host role
  selection, and opening mission lead to the first Turret. The first Turret murder is
  resolved before the first normal breakfast.
- A normal cycle is: **breakfast → mission → public social/deliberation → Round Table
  → Turret**. Opening, recruitment night, Seer/final transition, and finale are
  explicit overrides; the engine may not silently skip or reorder phases.

**Round Table and ties**

- Ordinary ballots are private and written; reveal/explanation is public and
  sequential. Ordinary banishment reveals role. UK S3 final-stage banishments do not.
  BBC’s finale report documents the UK S3 non-reveal and Seer:
  https://www.bbc.com/news/articles/c8xqgr44nd7o
- A highest-tally tie triggers a runoff whose targets are only the tied contestants.
  `uk_s3` records the runoff voters as alive non-tied contestants and resolves a
  second deadlock randomly among the contestants still tied. **Confidence: medium.**
  This ladder comes from the secondary UK format record
  https://en.wikipedia.org/wiki/The_Traitors_(British_TV_series), not a published BBC
  production rulebook, and must not be generalized to another ruleset.

**Shields, murder, and recruitment**

- A mission may produce zero, one, or many Shield holders. Every grant records public
  or private visibility independently, protects only from murder, and expires after
  its designated murder cycle.
- All living Traitors know one another, deliberate collaboratively, and may target
  only an alive Faithful; Shield resolution occurs after the team decision.
- Standard recruitment is director-triggered and replaces ordinary murder. Acceptance
  converts the target immediately and refreshes team knowledge; decline leaves the
  target Faithful. The contract resolves either outcome with no ordinary murder.
  **Confidence on the declined-offer/no-murder edge: medium** because the BBC says the
  recruit must agree but does not publish that night-resolution sentence verbatim.
- A sole-Traitor ultimatum is “join or die.” Acceptance converts the target and the new
  pair may murder one other alive Faithful; decline immediately murders the recruitment
  target with no additional murder. These edge details use the secondary UK format
  record above and are not assumed for other territories.

**Seer and final stage**

- The highest individual earner in the relevant mission is only the Seer candidate.
  The power vests if that candidate survives the relevant banishment. It permits one
  private, truthful role reveal from one selected contestant to the Seer; public
  accounts afterward may be false. No ordinary murder follows, and play transitions
  to the no-murder final sequence.
- The target final-stage roster is four, after the final Round Table, and the minimum
  roster is two. Above that minimum, players repeatedly choose **End** or **Banish**.
  End must be unanimous; Banish causes a private ballot followed by sequential public
  reveal, then the loop repeats only while the roster remains above two. Reaching the
  minimum roster automatically ends the game. There is no murder and no role reveal
  on these banishments.
- No winner exists before either valid end condition: unanimous End above the minimum,
  or automatic termination when the minimum roster is reached. Arithmetic parity is
  not terminal, and a timeout records an unresolved game. Peacock’s official explainer
  corroborates the shared final-four End/Banish structure:
  https://www.peacocktv.com/blog/how-the-traitors-finale-works

**Capabilities and knowledge**

- Dagger is disabled and absent from `uk_s3`. That does not make it fictional:
  Peacock officially documents the Dagger in US Season 4 at
  https://www.peacocktv.com/blog/dagger-twist-on-the-traitors-explained.
- Public sees no living roles. A contestant knows their own role plus valid reveal and
  private-power results. Traitors additionally know living teammates. Host and audience
  may hold complete ground truth, but those remain distinct projections.

### 3. Versioned regional/season deltas

- **UK Traitor count:** “three initial Traitors” is season-specific. The wider UK
  format record describes at least three; Series 2 added a fourth by opening-night
  recruitment, and later seasons use additional twists.
- **UK/US Shields:** murder-only protection is the baseline, but count, acquisition,
  duration, and visibility vary by mission and season. Multiple simultaneous holders
  are valid.
- **Australia Series 1:** the Enhanced Shield also protected from banishment. Do not
  transfer that scope to UK/US contracts.
- **UK/US Series/Season 3:** Seer and final-day role non-reveal are versioned late-game
  rules, not a universal “2025 rule.” NBC’s US S3 account is
  https://www.nbc.com/nbc-insider/the-traitors-who-won-season-3-finale-recap.
- **US Season 4:** Dagger is a legitimate double-vote capability, time-limited and not
  usable in the finale; it did not get “replaced” by Seer.
- Countback, blackmail, enhanced-Shield, and dilemma endgames require their own sourced
  contracts. They are not defaults inherited by `uk_s3`.

### 4. Unverified production tendencies

The following may inform a Director’s dramatic preference but are not hard mechanics:

- Production may offer recruitment when Traitor numbers become low; there is no
  verified rule requiring two Traitors at final six.
- Murders may stop late to produce a desired finale roster, but no public universal
  “no murder after final five” rule was found. `uk_s3` stops ordinary murder only at
  the sourced Seer/final transition.
- On Trial, Death List, murder-in-plain-sight, and Secret Traitor beats are optional,
  season-specific twists and require explicit overrides.
- Host/producer casting choices and diversity aims are production practice, not
  mechanical constraints. The former mandatory gender/ethnicity claim is unsupported.
- Netherlands countback and some reported dilemma/blackmail details remain outside this
  pass until primary or sufficiently strong territory-specific evidence is captured.

***

## **Spatial Graph and Castle Layout**

### The Castle Environment

The game unfolds at **Ardross Castle**, a 19th-century Scottish Baronial structure located 25-30 miles north of Inverness in the Scottish Highlands [10][11]. The castle sits within over 100 acres of parkland along the River Alness, surrounded by formal gardens, rolling hills, and misty Highland glens [12][10].

### Atmospheric Elements

The production creates immersive medieval ambiance through strategic sensory design [13]. Fire teams maintain torches and wood fires throughout the castle, producing distinctive smells that psychologically ground players in the historic setting [13]. Candlelit Round Tables, sweeping staircases, intricate rooflines, turrets, and battlement-like architectural features contribute to the Gothic atmosphere [14][11].

### Key Locations and Their Functions

**Round Table Chamber**: The primary location for public confrontation and banishment votes. Features dramatic candlelit setup with Gothic ambiance [14]. Designed for maximum psychological pressure during accusations and debates. Interaction multiplier: High (group dynamics intensified).

**Traitors' Turret**: Secret meeting room accessible only to Traitors for murder discussions and strategic planning [2]. Complete privacy required; no Faithful access. This space creates the show's central deception mechanic.

**Breakfast Hall/Dining Room**: Morning gathering location where players discover who was murdered overnight [2]. Moderate privacy level; designed for group meals and initial daily reactions.

**Castle Grounds**: Expansive outdoor areas used for physical missions and team challenges [5][11]. Over 100 acres of parkland, gardens, and natural Highland terrain. Variable privacy; allows for alliance formation during mission downtime.

**Individual Quarters**: Private sleeping areas where players rest between game phases. High privacy; minimal interaction unless specifically visiting another player's room.

**Mission Zones**: Designated areas within grounds or castle rooms for specific challenges. Can include water features, obstacle courses, timed puzzle areas, and strategic challenge spaces [7].

***

## **Social Dynamics and Casting Archetypes**

### Core Archetypes

**The Misguided Survivor**: Players who conflate longevity with skill, failing to recognize they're kept around due to incompetence rather than strategic value [15]. These contestants provide comedy and eventual satisfying downfalls. Strategic drive: Survival over strategy.

**The Comedic Psychic**: Attention-seeking players who make wild accusations and dramatic pronouncements about Traitor identities [15]. Often eliminated quickly due to disruptive antics. Strategic drive: Entertainment and spotlight.

**The Bitter Traitor**: Banished Traitors who leave breadcrumbs pointing to their former allies out of spite [15]. This archetype creates dramatic tension and strategic complications for remaining Traitors.

**The Infatuated Faithful**: Players whose romantic interest in a Traitor clouds their judgment, leading to disastrous decisions for the Faithful team [15]. Strategic drive: Emotional connection over logic.

**The Quirky Outsider**: Neurodivergent or unconventional players who face undue suspicion simply for not conforming to expected behavior patterns [15]. Often misread by other contestants.

**The Charming Sociopath**: Charismatic Traitors whose good looks and magnetic personalities allow them to evade detection despite erratic behavior [15]. Strategic drive: Manipulation through charm.

**The Incompetent Authority Figure**: Retired law enforcement or military personnel who play so poorly it raises concerns about their professional competence [15]. Often trusted initially due to perceived credibility.

**The Prodigy**: Exceptionally skilled Faithfuls who excel at identifying Traitors but are eliminated before the finale due to being threats [15]. Strategic drive: Truth-seeking and logical deduction.

**The Zealot**: Players who immerse themselves completely in their role (Traitor or Faithful), taking it on as core personality [15]. High conviction; potentially sanctimonious.

**The Romantic**: Believes being a Traitor is inherently evil; assumes friends would never betray them [15]. Often overlaps with the "jock-lover" who equates mission performance with Faithful status.

**The Smug Player**: Can manifest as either Smug Traitor or Smug Faithful [15]. Exhibits moral superiority, admonishing others for unethical play or "dirty" tactics.

**The Mischievous Operator**: Embodied by players who employ Machiavellian tactics, form overt alliances, and clearly enjoy the thrill of deception [16]. Bend truth regularly; charismatic manipulators.

**The Aloof Wanderer**: Exudes relaxed demeanor, appears indifferent, may not fully grasp game rules [17]. Cheerful and youthful; personality remains consistent regardless of role.

**The Charismatic Leader**: Highly valued team member with strong influence over Round Table discussions [17]. As Faithful, poses significant threat to Traitors; as Traitor, easily misleads others while concealing intentions.

***

## **Global Flavor and Lore (In-Game Universe)**

### Cultural Setting

The game exists within a heightened reality where **Highland Gothic** aesthetics merge with contemporary British culture. The castle serves as a liminal space removed from ordinary life, where Victorian grandeur meets modern psychological warfare [18].

### Historical Context

The Scottish Highlands carry a legacy of deception, treachery, and illusion [18]. The *Gàidhealtachd* (Highlands and islands of Scotland) provides thematically appropriate backdrop for a game centered on trust and betrayal. The region's association with controversial historical figures—including the first Duke of Sutherland connected to Highland Clearances—adds layers of thematic resonance to the castle's use [18][11].

### In-Universe Brands and Products

To avoid real-world references, the simulation should employ fictional equivalents:

**Food and Beverage**:
- **Highland Spring Co.** (water)
- **Cairngorm Coffee Roasters** (coffee brand)
- **Heather & Thistle Crisps** (snacks)
- **Loch Provisions** (meal supplier)
- **Royal Oak Spirits** (alcoholic beverages)

**Clothing and Personal Items**:
- **Baronial Casual Wear** (everyday clothing)
- **Tartan & Stone Outfitters** (outdoor mission gear)
- **Inverness Essentials** (toiletries)

**Entertainment and Communication**:
- **CastleVision** (in-universe production company)
- **The Highland Herald** (newspaper references)
- **ScotNet** (internet/social media equivalent)

### Game Show Lore

Previous simulated seasons should include legendary moments that agents can reference:

**Season 1 ("The Aberdeen Blindside")**: A charismatic Traitor convinced the entire group to banish their strongest Faithful ally, only to be exposed in the final four when a recruited Faithful turned on them.

**Season 2 ("The Edinburgh Strategy")**: Three Traitors made it to final five but imploded due to internal paranoia, with two Traitors banishing the third, leading to Faithful victory.

**Season 3 ("The Inverness Gambit")**: A single Traitor survived from final ten to final three by successfully recruiting twice and playing both sides against each other.

These references create a sense of game history and strategic precedent that sophisticated players might invoke.

***

## **Agent Persona and Backstory Guidelines**

### Required Demographic Fields

Each agent must have complete demographic grounding to behave authentically:

**Age**: Specify exact age (typically 20-65) with consideration for generational perspective and life experience.

**Geographic Origin**: Include specific UK region (e.g., Manchester, Glasgow, Cardiff, Belfast, London) or international background with immigration story. Regional accents, cultural references, and local pride should inform dialogue.

**Occupation**: Detailed current profession with specific workplace context (e.g., "NHS nurse specializing in emergency pediatrics at Royal Manchester Children's Hospital" rather than generic "nurse").

**Socioeconomic Background**: Class markers, educational attainment, economic stability, and cultural capital inform worldview and strategic approach.

**Ethnicity and Cultural Heritage**: Specific cultural background (e.g., British-Bangladeshi, Scottish-Pakistani, Afro-Caribbean British) shapes identity, potential microaggressions faced, and community connections.

### OCEAN Personality Traits

Each agent requires scored personality dimensions on 1-10 scale:

**Openness**: Willingness to try new strategies, creativity in deception, comfort with ambiguity
**Conscientiousness**: Organization, rule-following, methodical gameplay vs. chaotic approach
**Extraversion**: Social energy, alliance-building capability, comfort in group settings
**Agreeableness**: Cooperation tendency, conflict avoidance, empathy levels
**Neuroticism**: Emotional stability under pressure, anxiety responses, paranoia susceptibility

These scores should directly influence strategic decision-making and social interactions.

### Backstory Elements

**Key Relationships**: Define 2-3 significant people in agent's life (partner, parent, best friend, child) who motivate them. Include specific anecdotes and emotional stakes for winning prize money.

**Formative Trauma or Challenge**: Past experiences that shaped personality (e.g., financial hardship, betrayal by friend, overcoming discrimination, family loss). This informs trust issues, resilience, and trigger points.

**Political Leanings**: Specific positions on social issues, political party affiliation or independence, and how this affects perceptions of fairness, authority, and morality in game context.

**Religious/Philosophical Background**: Spiritual beliefs or secular philosophy that inform ethical boundaries, approach to deception, and judgment of others' behavior.

**Hobbies and Interests**: Specific passions (beyond generic "travel" or "fitness") that provide conversation material and bonding opportunities with other players.

**Strategic Motivation**: Clear articulation of why they're playing (debt elimination, family support, business startup, proving themselves) with specific monetary goals and backup plans.

### Grounding in Research Findings

Personas should reflect contemporary UK reality TV culture [15][17]. Recent seasons demonstrate increased diversity in age, regional representation, and neurodivergent contestants [15]. Agents should avoid anachronistic references and maintain cultural authenticity to their stated backgrounds.

***

## **Narrative Orchestration and Director Agent Rules**

### The Host/Director Role

The host (in official versions, Claudia Winkleman) presents the game and its twists [2][14]. In simulation, the Director Agent is a narrative participant, not an alternate rules engine. It must:

**Obey the selected ruleset**: Request only twists and phase overrides permitted by the loaded contract. `uk_s3` recruitment is director-triggered, but no balance target guarantees a minimum number of Traitors at any roster size.

**Preserve rule ownership**: The Director may propose a Shield opportunity, recruitment offer, or other configured twist; the authoritative engine validates and resolves it. The Director cannot add a Dagger, infer a winner, alter role knowledge, or skip a required phase through narration.

**Summarize Key Moments**: After each Round Table, generate narrative summaries capturing compelling arguments, shifting alliances, emotional peaks, and strategic miscalculations without leaking information unavailable to the selected knowledge view [2].

**Manage Pacing**: Use missions to build the shared pot and create character-revealing choices. Do not assign role-conditioned sabotage or silently change prize, Shield, or finale mechanics.

**Respect hidden roles**: Public and contestant-facing narration may reveal a role only when the authoritative rules event does. Recruitment and Seer meetings use their explicit private knowledge views.

### Twist Timing Guidelines

Timing is contract-driven. General “early/mid/late” pacing notes are creative tendencies only: they cannot trigger mechanics by day number, force recruitment when Traitors are low, guarantee a final-four path, or override `uk_s3`'s opening, Seer, and final-stage transitions.

### Narrative Documentation

The Director Agent should maintain running documentation of:

**Alliance Map**: Who trusts whom, identified sub-groups, and shifting loyalty patterns
**Strategic Moves Log**: Significant gameplay decisions, successful deceptions, and critical errors
**Emotional Arc Tracking**: Character development, relationship evolution, and breaking points
**Audience-Worthy Moments**: Quotable lines, dramatic confrontations, and blindside reactions suitable for highlight reels

This documentation ensures consistent character behavior and creates rich narrative texture across episodes.

***

This World Bible provides the foundational framework for grounding LLM agents in The Traitors universe, enabling them to behave as authentic contestants rather than generic characters [1][2][15][17][14][10][13][5][18][11][6][8].

Sources
[1] The Traitors: How the Show Works https://www.bbc.co.uk/programmes/articles/2xRtJpWRbKcwPdXs7bZnxxH/the-traitors-how-the-show-works
[2] How The Traitors Game Works https://www.peacocktv.com/blog/the-traitors-game-rules
[3] How to play traitors https://www.reddit.com/r/TheTraitors/comments/1abwr2j/how_to_play_traitors/
[4] The Traitors Game: Hosting the Ultimate Game of ... https://www.gamenightsgalore.com/post/traitors-blog
[5] The Traitors prize | How much do contestants win? - Radio Times https://www.radiotimes.com/tv/entertainment/reality-tv/the-traitors-prize-money-explained/
[6] The Traitors UK prize money revealed for the final - TellyMix https://tellymix.co.uk/the-traitors-uk-prize-money/
[7] I'm not always clear exactly where the prize money is being won on ... https://www.reddit.com/r/TheTraitors/comments/1oxnees/im_not_always_clear_exactly_where_the_prize_money/
[8] The Traitors (British TV series) - Wikipedia https://en.wikipedia.org/wiki/The_Traitors_(British_TV_series)
[9] Bannishing a traitor stops a murder. https://www.reddit.com/r/TheTraitors/comments/1oef4dh/bannishing_a_traitor_stops_a_murder/
[10] Where is 'The Traitors' UK Filmed? Inside the Scottish Castle Filming ... https://www.timeout.com/uk/news/where-was-the-traitors-filmed-inside-the-scottish-castle-from-season-3-you-can-actually-visit-010825
[11] Where is The Celebrity Traitors castle and can I stay there? https://www.bbc.co.uk/news/articles/c4njdj4kxw2o
[12] Where is The Traitors filmed? | BBC Countryfile https://www.countryfile.com/tv/where-is-the-traitors-filmed
[13] Everything you wanted to know about ‘The Traitors' castle but were afraid to ask https://www.latimes.com/entertainment-arts/awards/story/2025-06-09/the-traitors-peacock-us-uk-castle-questions-answered
[14] Celebrity Traitors Season 1 Ardross Castle, Inverness https://www.invernesspalacehotel.co.uk/blog/celebrity-traitors-season-1-ardross-castle-inverness/
[15] Having seen many seasons of the traitors here are some of the common personality types I've spotted https://www.reddit.com/r/TheTraitors/comments/1f0zsxa/having_seen_many_seasons_of_the_traitors_here_are/
[16] Cloaks, Daggers & Derailers: What The Traitors Teaches ... https://www.gfbgroup.com/post/cloaks-daggers-derailers-what-the-traitors-teaches-us-about-personality-under-pressure
[17] Traitors cast archetype, whats your favorite? : r/TheTraitors https://www.reddit.com/r/TheTraitors/comments/1hzyvac/traitors_cast_archetype_whats_your_favorite/
[18] The Traitors: the show's Highland setting is befitting a game of ... https://theconversation.com/the-traitors-the-shows-highland-setting-is-befitting-a-game-of-deception-221929
[19] The Traitors Wiki The Traitors Wiki - Fandom https://thetraitors.fandom.com/wiki/Traitors
[20] Recruitment | The Traitors Wiki | Fandom https://thetraitors.fandom.com/wiki/Recruitment
[21] The rules of the game make it nearly impossible… https://www.reddit.com/r/TheTraitors/comments/1atnemk/the_rules_of_the_game_make_it_nearly_impossible/
[22] CARD GAME https://media.gingerfox.co.uk/traitorsGame/assets/GFUKA23_THE_TRAITORS_WEB_ONLY_RULES_UPDATE.pdf
[23] How would you change The Traitors' game or TV show? https://www.realityblurred.com/realitytv/2024/03/traitors-us-2-editing-format-changes/
[24] Playing the Game: What Celebrity Traitors Reveals About ... https://www.falmouth.ac.uk/news/playing-game-what-celebrity-traitors-reveals-about-strategy-authenticity-and-self
[25] Ideas for Improving The Traitors : r/TheTraitors https://www.reddit.com/r/TheTraitors/comments/10e0p0y/ideas_for_improving_the_traitors/
[26] The Beginner's Guide to The Traitors https://www.youtube.com/watch?v=XLJZ6Ab82J0
[27] The Traitors Season 4 Cast Assessment https://www.youtube.com/watch?v=V6-uelSz0xw
[28] How to play The Traitors in the office https://www.cityam.com/slack-chat-murders-and-office-missions-how-to-play-the-traitors-at-work/
[29] Can game design help you beat The Traitors? https://www.eurogamer.net/can-game-design-help-you-beat-the-traitors
[30] 🔥 The Traitors UK MBTI Personality Types https://www.personality-database.com/profile?pid=2&sub_cat_id=35889
[31] How to Play The Traitors in the Office - Step-By-Step Guide https://www.tiktok.com/@regattaoutdoors/video/7330350514347035937?lang=en-GB
[32] "The Traitors doesn't work as a format" https://www.reddit.com/r/TheTraitors/comments/1iqpx92/the_traitors_doesnt_work_as_a_format/
[33] Plan a Traitors-Style Group Adventure in the Scottish Highlands https://roamwest.co.uk/journal/plan-a-traitors-style-group-adventure-in-the-scottish-highlands
[34] What is the advantage of banishing someone immediately ... https://www.reddit.com/r/TheTraitors/comments/1aqlfrw/what_is_the_advantage_of_banishing_someone/
[35] Hit TV shows like 'The Traitors' inspiring travel on Airbnb across Britain https://news.airbnb.com/en-uk/the-traitors-scottish-castles-airbnb/
[36] Inside The Traitors Filming Location: Castle Interiors You Can Recreat https://malaartco.com/blogs/news/inside-the-traitors-filming-location-castle-interiors-you-can-recreate
[37] What would happen in the Traitors game if all the traitor... https://www.facebook.com/groups/2376187269406892/posts/2663224290703187/
[38] Where Is The Traitors Castle? (& 3 Dupes You Can Stay In)www.countryandtownhouse.com › travel › the-traitors-filming-locations https://www.countryandtownhouse.com/travel/the-traitors-filming-locations/
