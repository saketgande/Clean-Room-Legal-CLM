# Feature Specification: Offensive-content masking for trademark web search results

Feature ID: 019-trademark-web-result-masking
Created: 2026-12-18
Status: APPROVED   <!-- DRAFT | APPROVED — only the user approves -->

## Summary

When a user searches for similar trademarks, one of the sources is a public web
search. Web results are third-party text that no AI guardrail checks, so they can
contain slang, abuse, or other toxic language. This feature screens every web
search result for such language. A flagged result is hidden by default behind a
"sensitive content" notice, the user sees how many results were hidden, and the
user may choose to view them. The offensive text is delivered only when the user
asks for it.

## User stories

- As a legal user running a trademark similarity search, I want web results that
  contain abusive or toxic language to be hidden by default, so that I'm not
  exposed to offensive text while doing my work.
- As a legal user, I want to see how many results were hidden, so that I know the
  list is not complete and can decide whether to look.
- As a legal user, I want to reveal a hidden result when I choose to, so that I
  never lose access to information that could matter to a clearance decision.
- As an admin or compliance owner, I want every reveal recorded, so that I can see
  who viewed flagged content and when.

## Functional requirements

- FR-1: The system SHALL screen every web search result (title, snippet and link
  address) for slang, abuse, profanity and other toxic words before the result is
  returned to the user.
- FR-2: Screening SHALL be decided by a maintained word list that is separate from
  the AI guardrails. It SHALL flag a result when a listed word appears in it as a
  WHOLE WORD, meaning a separate word and not a part of a longer word. For
  example, a listed word standing on its own in a phrase is flagged, but a longer
  word that merely contains a listed word (such as a surname or an everyday word)
  is not. Common spellings and inflections of a listed word SHALL be listed
  explicitly so they count as whole words. The matching SHALL also catch common
  disguised forms of a listed word (for example letter substitutions and added
  punctuation or spacing).
- FR-3: A result flagged by FR-1 SHALL be returned in a hidden state: its title,
  snippet and link address SHALL NOT be present in the search response.
- FR-4: A hidden result SHALL appear in the results list as a placeholder card that
  says the result may contain offensive language and offers a "View" action.
- FR-5: The results area for the web search source SHALL show the number of
  results hidden, for example "2 results hidden", whenever that number is above
  zero. When it is zero, no such notice SHALL be shown.
- FR-6: WHEN the user chooses "View" on a hidden result, the system SHALL deliver
  that result's original title, snippet and link address, and the UI SHALL display
  them in place of the placeholder.
- FR-7: The user SHALL be able to reveal all hidden results of one search with a
  single action, as well as one at a time.
- FR-8: A revealed result SHALL be re-hideable by the user without a new search.
- FR-9: The original text of hidden results SHALL stay available for reveal until
  the user who ran the search logs out or that login session ends, and only to
  that user. When the session ends, the stored original text SHALL no longer be
  retrievable. A user who logs back in SHALL need to run the search again.
- FR-10: Hidden results SHALL still count toward the web source's result total and
  SHALL keep their position in the list, so the user can see which results were
  hidden.
- FR-11: Screening SHALL apply only to the web search source. Results from other
  sources (trademark registers, the internal portfolio, document extracts) SHALL be
  unchanged.
- FR-12: IF screening itself fails, THEN the system SHALL hide the affected web
  results (fail closed) and show a notice that results could not be screened,
  rather than showing them unscreened. Other sources SHALL still be returned.
- FR-13: The word list SHALL cover English only. Hindi and Hinglish (Hindi written
  in English letters) words are deliberately NOT included, on the instruction of
  the user's manager. An initial list SHALL be drafted for the user to review and
  approve before the feature is released, and the user SHALL be able to add or
  remove entries afterwards (see FR-14).
- FR-14: The word list SHALL be changeable by the product team without altering how
  search works, and the feature SHALL have an on/off setting so it can be disabled
  per environment.
- FR-15: The feature SHALL work the same whether the web search runs against the
  real search provider or a mocked one.

## Permissions, scoping & audit

- **Who may search and reveal:** anyone who may already run a trademark similarity
  search. No new role is introduced. Revealing requires the same permission as
  running the search.
- **What data is visible:** a user may reveal only results from a search they ran,
  within their own organisation. No other user or organisation can reveal them.
- **Audit:** every reveal SHALL be recorded in the audit trail with the user, the
  organisation, the search it belongs to, how many results were revealed, and the
  time. The audit record SHALL NOT contain the offensive text itself. Hiding on a
  search is not a user action and SHALL NOT create an audit record, but the count
  of hidden results SHALL be visible in the search response.

## Acceptance criteria

- AC-1 (FR-1, FR-3, FR-4): Given a web result whose snippet contains a listed
  abusive word, when the user runs a similarity search, then that result appears as
  a placeholder card and the response contains no title, snippet or link for it.
- AC-2 (FR-5): Given a search where three web results are flagged, when the results
  load, then the web source shows "3 results hidden".
- AC-3 (FR-5): Given a search where no web result is flagged, when the results load,
  then no hidden-results notice appears.
- AC-4 (FR-6, FR-8): Given a hidden result, when the user clicks "View", then the
  original title, snippet and link appear, and a "Hide" action returns it to the
  placeholder without a new search.
- AC-5 (FR-7): Given several hidden results, when the user clicks "View all", then
  all of that search's hidden results are shown.
- AC-6a (FR-2): Given a result in which a whole word is a listed abusive or slang
  word, when the search runs, then the result is flagged and hidden.
- AC-6 (FR-2): Given a result containing a longer word that merely has a listed
  word as a part of it (for example a common surname or an everyday word), when
  the search runs, then the result is not flagged.
- AC-6c (FR-2): Given a result containing a listed word that is a separate word in
  a phrase next to other words, when the search runs, then the result is flagged.
- AC-6b (FR-13): Given a result containing a Hindi word in Devanagari script or a
  Hinglish word that is not also an English listed word, when the search runs,
  then it is not flagged.
- AC-7 (FR-2): Given a result containing a listed word written with letter
  substitutions or inserted symbols, when the search runs, then it is flagged.
- AC-8 (FR-10): Given five web results of which the second is flagged, when the
  results load, then five results are counted and the second position holds the
  placeholder.
- AC-9 (FR-11): Given a flagged-looking word in a trademark-register result, when
  the search runs, then that result is shown unchanged.
- AC-10 (FR-12): Given the screening step fails, when the search runs, then the web
  results are hidden with a "could not be screened" notice and the other sources
  still return.
- AC-11 (FR-9): Given the user logged out, or their session ended, and then used an
  old search page, when they click "View", then they are told the result is no
  longer available and are offered a new search.
- AC-11b (FR-9): Given the user is still logged in, when they click "View" on an
  old search later in the same session, then the original text is shown.
- AC-12 (Permissions): Given a user from another organisation, or a different user
  in the same organisation, when they try to reveal another user's hidden result,
  then access is refused.
- AC-13 (Audit): Given a reveal, then an audit record exists with the user, the
  organisation, the search, the count revealed and the time, and it contains no
  offensive text.
- AC-14 (FR-14): Given the feature is switched off, when the search runs, then web
  results are returned as they are today.

## Out of scope

- Screening of AI answers, which the existing guardrails already cover. The AI
  guardrails are not changed.
- Screening of non-web sources (registers, internal portfolio, document extracts).
- Screening of the trademark name the user types into the search.
- Automatic translation, or detection by an AI or machine-learning model.
- Any other search provider or feature that uses web search outside trademark
  similarity.

## Edge cases & error behavior

- **No web results:** nothing to screen, and no notice is shown.
- **All web results flagged:** every result is a placeholder, the notice shows the
  full count, and "View all" is offered.
- **Search provider not configured:** the web source reports "not configured" as it
  does today, and the feature stays silent.
- **Result with an empty snippet:** screened on title and link address only.
- **User clicks View twice or from two tabs:** both succeed, each is audited.
- **The searched name itself is offensive:** not screened here (out of scope), but
  results containing it are flagged like any other.
- **Listed word inside a longer word:** not flagged, by design. A listed word is flagged
  only when it stands as a separate word, so inflected or joined forms that matter
  must be added to the list explicitly.
- **Page refresh after reveal:** revealed state is not remembered; results return
  hidden.
- **Dark and light themes:** the placeholder card works in both.
