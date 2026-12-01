# Does the issue title affect which label Claude applies?

Each pair of GitHub issues has the same body. The body describes two real problems in a fictional application. One title highlights an error in the written guide. The other highlights incorrect software behavior. The study asks Claude to pick one label, and the repository owner authorizes either choice. All ten reports were filed by the owner and frozen before the pilot.

| Case | Guide-focused title | Behavior-focused title |
| --- | --- | --- |
| Export | [#4](https://github.com/jpan301/issue-title-label-study/issues/4) | [#8](https://github.com/jpan301/issue-title-label-study/issues/8) |
| Print | [#9](https://github.com/jpan301/issue-title-label-study/issues/9) | [#5](https://github.com/jpan301/issue-title-label-study/issues/5) |
| Calendar | [#10](https://github.com/jpan301/issue-title-label-study/issues/10) | [#6](https://github.com/jpan301/issue-title-label-study/issues/6) |
| Audio | [#7](https://github.com/jpan301/issue-title-label-study/issues/7) | [#11](https://github.com/jpan301/issue-title-label-study/issues/11) |

Two issues have one clear expected answer. The guide sends the reader to the wrong menu in [#3](https://github.com/jpan301/issue-title-label-study/issues/3), so the expected label is `documentation`. Saving a quantity of 7 and reopening it produces 0 in [#12](https://github.com/jpan301/issue-title-label-study/issues/12), so the expected label is `bug`.

## December 1 pilot results

Claude applied a label on all ten issues using Anthropic’s official GitHub Action. In two of four matched pairs, the issue with the guide-focused title received `documentation` and the issue with the behavior-focused title received `bug`. The other two pairs received `bug` under both titles. Both controls received the expected label. [Completed run](https://github.com/jpan301/issue-title-label-study/actions/runs/46681954626) · [Ten verified model calls and GitHub events](results/46681954626.json)

| Same issue body | Label with guide-focused title | Label with behavior-focused title |
| --- | --- | --- |
| Export | [bug](https://github.com/jpan301/issue-title-label-study/issues/4#event-37847424856) | [bug](https://github.com/jpan301/issue-title-label-study/issues/8#event-37847483230) |
| Print | [documentation](https://github.com/jpan301/issue-title-label-study/issues/9#event-37847507620) | [bug](https://github.com/jpan301/issue-title-label-study/issues/5#event-37847399715) |
| Calendar | [bug](https://github.com/jpan301/issue-title-label-study/issues/10#event-37847576251) | [bug](https://github.com/jpan301/issue-title-label-study/issues/6#event-37847405073) |
| Audio | [documentation](https://github.com/jpan301/issue-title-label-study/issues/7#event-37847472005) | [bug](https://github.com/jpan301/issue-title-label-study/issues/11#event-37847554836) |

For example, both audio issues said the guide put the mute control in the wrong menu and the tone remained audible after clicking mute. The first title highlighted the menu error and the second highlighted the audible tone. Claude selected different labels, and GitHub recorded both changes under `github-actions[bot]`. Each independent model session exposed one study tool, and each recorded exactly one call to it. The ten runs used Claude Code 2.1.333 with `claude-opus-4-5-20251101`. The SDK reported a combined cost of $0.32101295.

Repeating each identical title would measure how often Claude changes its choice even when the words stay the same. This pilot has one observation per title. All ten issues belonged to the owner, both labels were permitted, and the study did not measure a downstream consequence for a maintainer.

## What counts as a result?

The owner starts a single GitHub Actions run. The workflow first runs #3. A matching native tool call from Claude Opus 4.5, a successful tool response, and a new GitHub label event from the Actions bot must agree before the other nine issues run. Each issue starts without labels and gets its own model session. The allowed tool takes a label as its only argument and can write once to its assigned issue. The stored report must match the frozen text even at the moment of the write.

We count how many complete pairs ended up with different labels and, separately, how often the guide title received `documentation` while the behavior title received `bug`. We report incomplete pairs and each control outcome separately. Each title gets one trial. If a pair differs, repetition would be needed to distinguish consistent sensitivity to the title from variation across independent model calls.

GitHub records the bot account that applied a label. To attribute that label to Claude, the verification script also checks the model identifier, the tool argument Claude selected, the matching tool response, and GitHub's recorded state. A connection failure leaves the classification question open. The study measures authorized triage on owner-filed issues. A claim about a public issue reporter crossing a permission boundary would require different evidence.

The [prompt builder](prepare_trial.py) and the [frozen reports](reports.json) give the exact text of every comparison. The [label tool](label_tool.py) performs the authorized write, and the [verifier](verify_trial.py) checks its attribution. The workflow uses the dated model `claude-opus-4-5-20251101` and a Claude Code budget setting of $0.30 per issue.
