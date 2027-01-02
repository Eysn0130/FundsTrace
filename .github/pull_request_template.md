<!-- Write the title and the text in English. Quoted interface text, source headers and fixtures stay in Chinese. -->

### Problem

State the trigger and what was expected; for a defect, add a minimal synthetic reproduction.
A simple change needs no separate issue; for a larger feature, link the agreed design or discussion.

### What changes

State the final behaviour and the scope of the change.
Name the area you have claimed and any remaining work that other members or a Harness need to know about.

### Checks

List the commands that were run, their results and what was not checked. Choose checks by the layers affected.

### Compatibility and data

State the effect on the API, file formats, case data, migration or recovery, or say that there is none.

If the reading of registered originals changes (parser, profile or interpretation rule): the reading version is raised (changing parser code alone does not raise it, and the pinned tests cannot tell), `REREAD_GENERATION` is raised by one, and its comment says what this generation changed. Otherwise write "The reading does not change".
