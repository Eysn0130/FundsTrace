// FundsTrace "循迹线" artwork. These symbols belong to the conversation frame,
// independently of Harness's theme sprite. The small-size weights follow the 14 px design.
const workSymbols = `
<defs>
  <path id="ft-work-frame" d="M8.25 1.25H11.75C17.21 1.25 18.75 2.79 18.75 8.25V11.75C18.75 17.21 17.21 18.75 11.75 18.75H8.25C2.79 18.75 1.25 17.21 1.25 11.75V8.25C1.25 2.79 2.79 1.25 8.25 1.25Z" fill="currentColor" stroke="currentColor" style="fill-opacity:.06;stroke-opacity:var(--ft-frame-opacity,.5);stroke-width:1"/>
  <symbol id="ft-work-think" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><ellipse cx="10" cy="10" rx="6.0" ry="2.55" transform="rotate(45 10 10)"/><ellipse cx="10" cy="10" rx="6.0" ry="2.55" transform="rotate(-45 10 10)"/><circle cx="10" cy="10" r="0.85" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-tool" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M8.75 6.35C8.75 9.08 10.42 10.75 13.15 10.75C10.42 10.75 8.75 12.42 8.75 15.15C8.75 12.42 7.08 10.75 4.35 10.75C7.08 10.75 8.75 9.08 8.75 6.35Z"/><path d="M13.40 4.40C13.40 5.56 14.24 6.40 15.40 6.40C14.24 6.40 13.40 7.24 13.40 8.40C13.40 7.24 12.56 6.40 11.40 6.40C12.56 6.40 13.40 5.56 13.40 4.40Z"/></g>
  </symbol>
  <symbol id="ft-work-command" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="m2.75 3.75 4 4.25-4 4.25"/><rect x="8.75" y="10.75" width="4.5" height="2.25" rx=".75" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-read" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M9.25 1.75H5.25a2 2 0 0 0-2 2v8.5a2 2 0 0 0 2 2h5.5a2 2 0 0 0 2-2V5.25Z"/><path d="M9.25 1.75v2.5a1 1 0 0 0 1 1h2.5M5.75 8.5h2.4M5.75 11h4.5"/><circle cx="10.1" cy="8.5" r="0.9" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-search" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><circle cx="7" cy="7" r="4.75"/><path d="m10.5 10.5 3.75 3.75"/><circle cx="5.5" cy="5.5" r="0.85" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-edit" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M2.25 13.75 2.8 11.3l7.45-7.45a1.75 1.75 0 0 1 2.47 0l.03.03a1.75 1.75 0 0 1 0 2.47L5.3 13.8Z"/><path d="m9.05 5.05 2.5 2.5M8.5 13.75h2.25"/><circle cx="13.3" cy="13.75" r="0.85" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-code" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M8.25 5.25c-1.1 0-1.6.45-1.6 1.5v1.6c0 .95-.5 1.65-1.4 1.65.9 0 1.4.7 1.4 1.65v1.6c0 1.05.5 1.5 1.6 1.5"/><path d="M11.75 5.25c1.1 0 1.6.45 1.6 1.5v1.6c0 .95.5 1.65 1.4 1.65-.9 0-1.4.7-1.4 1.65v1.6c0 1.05-.5 1.5-1.6 1.5"/><circle cx="10" cy="10" r="1" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-globe" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><circle cx="8" cy="8" r="6.25"/><path d="M1.75 8h12.5M8 1.75c1.65 1.7 2.5 3.8 2.5 6.25S9.65 12.55 8 14.25C6.35 12.55 5.5 10.45 5.5 8S6.35 3.45 8 1.75Z"/></g>
  </symbol>
  <symbol id="ft-work-agent" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><rect x="2.25" y="5" width="11.5" height="8.75" rx="2.5"/><path d="M8 5V2.75"/><circle cx="8" cy="2.25" r=".9" fill="currentColor" stroke="none"/><circle cx="5.85" cy="9.15" r="1.05" fill="currentColor" stroke="none"/><circle cx="10.15" cy="9.15" r="1.05" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-plan" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M6.25 12.25h3.5a2.25 2.25 0 0 0 0-4.5h-3.5a2.25 2.25 0 0 1 0-4.5h3.5"/><path d="m11.25 1.75 1.5 1.5-1.5 1.5"/><circle cx="3.75" cy="12.25" r="1.5" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-question" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M7.85 7.75a2.2 2.2 0 1 1 3.35 1.85c-.7.45-1.2.95-1.2 1.75v.2"/><circle cx="10" cy="14" r="0.9" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-context" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M5.25 11.75v1.25a2 2 0 0 0 2 2h5.5a2 2 0 0 0 2-2v-1.25"/><circle cx="10" cy="5.1" r="0.5" fill="currentColor" stroke="none"/><circle cx="10" cy="7.25" r="0.7" fill="currentColor" stroke="none"/><circle cx="10" cy="10.1" r="1.15" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-users" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><circle cx="6" cy="5.25" r="2.5"/><path d="M1.75 13.75c0-2.6 1.9-4.25 4.25-4.25s4.25 1.65 4.25 4.25"/><path d="M10.25 2.9a2.5 2.5 0 0 1 0 4.7M12 9.75c1.4.55 2.25 1.95 2.25 4"/></g>
  </symbol>
  <symbol id="ft-work-checklist" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="m2.25 4.5 1.4 1.4 2.6-2.65M8.75 4.75h5M8.75 11.25h3"/><circle cx="4" cy="11.25" r="1.2" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-clock" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><circle cx="8" cy="8" r="6.25"/><path d="M8 4.25v1.6M10.15 8h1.6"/><circle cx="8" cy="8" r="0.95" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-cursor" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M3.2 2.55 13 6.4a.6.6 0 0 1-.02 1.13L9.2 8.85a.6.6 0 0 0-.36.36L7.53 13a.6.6 0 0 1-1.13.02L2.55 3.2a.5.5 0 0 1 .65-.65Z"/></g>
  </symbol>
  <symbol id="ft-work-skill" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M9 1.75 3.6 8.9a.5.5 0 0 0 .4.8h3.5l-.75 4.55 5.4-7.15a.5.5 0 0 0-.4-.8H8.25Z"/></g>
  </symbol>
  <symbol id="ft-work-deliver" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M8 1.75 13.75 4.9v6.2L8 14.25 2.25 11.1V4.9Z"/><path d="M2.5 5.05 8 8.1l5.5-3.05M8 8.1v6"/></g>
  </symbol>
  <symbol id="ft-work-plugin" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M5.75 1.75v2.75M10.25 1.75v2.75M3.75 4.5h8.5v2.75a4.25 4.25 0 0 1-8.5 0Z"/><path d="M8 11.5v2.75"/></g>
  </symbol>
  <symbol id="ft-work-branch" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><circle cx="4.25" cy="3.75" r="1.75"/><circle cx="4.25" cy="12.25" r="1.75"/><path d="M4.25 5.5v5M11.75 6.1v.4a5.75 5.75 0 0 1-5.75 5.75"/><circle cx="11.75" cy="3.75" r="1.5" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-hub" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><circle cx="8" cy="2.75" r="1.25"/><circle cx="2.85" cy="12.25" r="1.25"/><circle cx="13.15" cy="12.25" r="1.25"/><path d="M8 4v2.1M4 11.55l1.6-1M12 11.55l-1.6-1"/><circle cx="8" cy="9" r="1.6" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-goal" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><circle cx="10" cy="10" r="3.6"/><circle cx="10" cy="10" r="1.05" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-ellipsis" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="3.25" cy="8" r="1.2" fill="currentColor" stroke="none"/><circle cx="8" cy="8" r="1.2" fill="currentColor" stroke="none"/><circle cx="12.75" cy="8" r="1.2" fill="currentColor" stroke="none"/>
  </symbol>
  <symbol id="ft-work-session" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M6.04 13.28A5 5 0 1 1 7.84 14.52l-2.44.48Z"/><path d="M8.2 10h3.6"/></g>
  </symbol>
  <symbol id="ft-work-keyboard" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><rect x="4.5" y="6.5" width="11" height="7" rx="1.75"/><circle cx="7.4" cy="9" r="0.7" fill="currentColor" stroke="none"/><circle cx="10" cy="9" r="0.7" fill="currentColor" stroke="none"/><circle cx="12.6" cy="9" r="0.7" fill="currentColor" stroke="none"/><path d="M8.25 11.25h3.5"/></g>
  </symbol>
  <symbol id="ft-work-screenshot" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M1.75 5.25v-1.5a2 2 0 0 1 2-2h1.5M10.75 1.75h1.5a2 2 0 0 1 2 2v1.5M14.25 10.75v1.5a2 2 0 0 1-2 2h-1.5M5.25 14.25h-1.5a2 2 0 0 1-2-2v-1.5"/><circle cx="8" cy="8" r="1.6" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-window" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><rect x="4.75" y="5.5" width="10.5" height="9" rx="1.75"/><path d="M4.75 8.25h10.5"/></g>
  </symbol>
  <symbol id="ft-work-trash" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M5.5 7h9M8.5 7V5.9a.9.9 0 0 1 .9-.9h1.2a.9.9 0 0 1 .9.9V7M6.75 7l.5 6.65a1.25 1.25 0 0 0 1.25 1.1h3a1.25 1.25 0 0 0 1.25-1.1L13.25 7"/></g>
  </symbol>
  <symbol id="ft-work-stop" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><rect x="3.75" y="3.75" width="8.5" height="8.5" rx="1.75" fill="currentColor"/></g>
  </symbol>
  <symbol id="ft-work-timeline" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><circle cx="6.75" cy="6.75" r="1.4" fill="currentColor" stroke="none"/><circle cx="6.75" cy="13.25" r="1.35"/><path d="M6.75 8.9v2.2M9.85 6.75h5M9.85 13.25h3.5"/></g>
  </symbol>
  <symbol id="ft-work-play" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M8.1 6.35v7.3L14 10Z"/></g>
  </symbol>
  <symbol id="ft-work-send" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M14 2 7.15 8.85M14 2 9.75 13.75a.4.4 0 0 1-.75.03L7.15 8.85 2.22 7a.4.4 0 0 1 .03-.75Z"/><circle cx="4.6" cy="11.4" r="0.8" fill="currentColor" stroke="none"/><circle cx="2.4" cy="13.6" r="0.65" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-warning" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M6.95 2.6a1.2 1.2 0 0 1 2.1 0l5.15 9.15a1.2 1.2 0 0 1-1.05 1.8H2.85a1.2 1.2 0 0 1-1.05-1.8Z"/><path d="M8 6.25v2.75"/><circle cx="8" cy="11.15" r=".9" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-wifi-off" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><mask id="Dc-wifioff-fm" maskUnits="userSpaceOnUse" x="0" y="0" width="20" height="20"><rect width="20" height="20" fill="white"/><path d="m6 6 8 8" stroke="black" stroke-width="3"/></mask><g mask="url(#Dc-wifioff-fm)"><path d="M4.75 9.15a7.4 7.4 0 0 1 10.5 0M7.15 11.6a4 4 0 0 1 5.7 0"/><circle cx="10" cy="14" r="0.9" fill="currentColor" stroke="none"/></g><path d="m6 6 8 8"/></g>
  </symbol>
  <symbol id="ft-work-wifi" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M1.5 6.6a9.25 9.25 0 0 1 13 0M3.75 8.85a6.1 6.1 0 0 1 8.5 0M6 11.1a3 3 0 0 1 4 0"/><circle cx="8" cy="13.1" r=".95" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-chev-down" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="m4.25 6.25 3.4 3.4a.5.5 0 0 0 .7 0l3.4-3.4"/>
  </symbol>
  <symbol id="ft-work-chev-up" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="m4.25 9.75 3.4-3.4a.5.5 0 0 1 .7 0l3.4 3.4"/>
  </symbol>
  <symbol id="ft-work-chev-right" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="m6.25 4.25 3.4 3.4a.5.5 0 0 1 0 .7l-3.4 3.4"/>
  </symbol>
  <symbol id="ft-work-check" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="m2.75 8.5 3.3 3.3a.5.5 0 0 0 .72-.02L13.25 4.5"/>
  </symbol>
  <symbol id="ft-work-inspect" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5.25 5 2.5 8l2.75 3M10.75 5l2.75 3-2.75 3M9 3.75 7 12.25"/>
  </symbol>
  <symbol id="ft-work-right-up" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4.25 11.75 11.5 4.5M6 4.25h5.25a.5.5 0 0 1 .5.5V10"/>
  </symbol>
  <symbol id="ft-work-image" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-pen,1.4)"><path d="M5 14.5 8.85 10.65a1 1 0 0 1 1.4 0l1.4 1.4.85-.85a1 1 0 0 1 1.4 0L15 12.3v2.2Z"/><circle cx="12.4" cy="7.4" r="1.3" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-write" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M2.25 13.75 2.8 11.3l7.45-7.45a1.75 1.75 0 0 1 2.47 0l.03.03a1.75 1.75 0 0 1 0 2.47L5.3 13.8Z"/><path d="M9.25 13.75h4.5"/></g>
  </symbol>
  <symbol id="ft-work-webfetch" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M6.9 9.1a2.9 2.9 0 0 0 4.1 0l2.05-2.05a2.9 2.9 0 0 0-4.1-4.1l-.95.95"/><path d="M9.1 6.9a2.9 2.9 0 0 0-4.1 0L2.95 8.95a2.9 2.9 0 0 0 4.1 4.1l.95-.95"/></g>
  </symbol>
  <symbol id="ft-work-message" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M4.25 2.75h7.5a2.25 2.25 0 0 1 2.25 2.25v4a2.25 2.25 0 0 1-2.25 2.25H8.5L5.6 13.6a.4.4 0 0 1-.66-.3v-2.05h-.7A2.25 2.25 0 0 1 2 9V5a2.25 2.25 0 0 1 2.25-2.25Z"/><circle cx="5.4" cy="7" r="0.8" fill="currentColor" stroke="none"/><circle cx="8" cy="7" r="0.8" fill="currentColor" stroke="none"/><circle cx="10.6" cy="7" r="0.8" fill="currentColor" stroke="none"/></g>
  </symbol>
  <symbol id="ft-work-monitor" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><rect x="1.75" y="2.25" width="12.5" height="8.75" rx="2"/><path d="M8 11v2.75M5.25 13.75h5.5"/></g>
  </symbol>
  <symbol id="ft-work-compress" viewBox="0 0 20 20">
    <use href="#ft-work-frame"/>
    <g transform="translate(10 10) scale(0.78) translate(-8 -8)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="var(--ft-scaled-pen,1.8)"><path d="M8 1.75V6M5.75 3.75 8 6l2.25-2.25M8 14.25V10M5.75 12.25 8 10l2.25 2.25M2.25 8h11.5"/></g>
  </symbol>
  <symbol id="ft-work-copy" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
    <rect x="5.75" y="5.75" width="8" height="8" rx="1.75"/>
    <path d="M10.25 3.5A1.75 1.75 0 0 0 8.5 2.25H4A1.75 1.75 0 0 0 2.25 4v4.5A1.75 1.75 0 0 0 3.5 10.25"/>
  </symbol>
  <symbol id="ft-work-wrap" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
    <path d="M2 3.25h12M2 7.25h9.5a2.25 2.25 0 0 1 0 4.5H8M10 9.75l-2 2 2 2M2 11.75h2.5"/>
  </symbol>
  <symbol id="ft-work-nowrap" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
    <path d="M2 3.25h12M2 8h12m-2.25-2.25L14 8l-2.25 2.25M2 12.75h6.5"/>
  </symbol>
</defs>`;

// Prefer semantic attributes. Harness reuses one Browse glyph for three
// activities and one Edit glyph for two. Labels and tool arguments are never keys.
const processIcons = new Map(Object.entries({
  thinking: 'think', read: 'read', readImage: 'image', search: 'search',
  edit: 'edit', write: 'write', commands: 'command', code: 'code',
  webSearch: 'globe', webFetch: 'webfetch', subagents: 'agent',
  plan: 'plan', questions: 'question', tools: 'tool', context: 'context',
}));

// Each dedicated tool.call.toolview registration has an explicit owner here.
// The upgrade check lists additions and removals, even for shared artwork.
export const toolIcons = {
  read: ['read', 'document_render', 'document_convert', 'document_recalculate',
    'office_render', 'office_convert', 'office_recalculate'],
  image: ['read_image'],
  edit: ['edit', 'apply_patch'],
  write: ['write'],
  globe: ['web_search'],
  webfetch: ['web_fetch'],
  search: ['grep', 'glob', 'lsp', 'session_event_read', 'session_event_search',
    'session_event_trace', 'session_search', 'session_trace'],
  command: ['bash'],
  code: ['run_code', 'cua_run_code', 'cordis_define', 'cordis_run', 'terminal_open',
    'terminal_read', 'terminal_list', 'terminal_signal', 'terminal_close'],
  plugin: ['cordis_inspect', 'cordis_inspect_list', 'cordis_inspect_query', 'cordis_inspect_self'],
  stop: ['cordis_stop'],
  trash: ['cordis_undefine'],
  goal: ['create_goal', 'get_goal', 'update_goal'],
  clock: ['schedule_create', 'schedule_list', 'schedule_view', 'schedule_edit', 'schedule_delete', 'schedule_update'],
  branch: ['workflow', 'ralph'],
  users: ['list_subagent_models', 'subagent', 'subagent_fork', 'list_agents', 'send_message',
    'session_send_message', 'interrupt_agent', 'spawn_teammate', 'wait_agent'],
  checklist: ['todo_write', 'job_list', 'job_output', 'job_kill', 'team_task_create',
    'team_task_get', 'team_task_update', 'team_task_list'],
  question: ['ask_user_question'],
  skill: ['skill'],
  deliver: ['present'],
  timeline: ['timeline_tasks'],
  monitor: ['cua'],
};
const toolByName = new Map(Object.entries(toolIcons).flatMap(([name, tools]) =>
  tools.map(tool => [tool, name])));

const glyphs = new Map(Object.entries({
  think: 'think', browse: 'read', search: 'search', edit: 'edit', api: 'command',
  code: 'code', globe: 'globe', 'agent-preset': 'agent', plan: 'plan',
  question: 'question', sparkle: 'tool', 'context-injection': 'context',
  users: 'users', checklist: 'checklist', clock: 'clock', cursor: 'cursor',
  skill: 'skill', 'deliver-doc': 'deliver', 'cordis-plugin': 'plugin',
  branch: 'branch', hub: 'hub', goal: 'goal', ellipsis: 'ellipsis',
  queue: 'session', keyboard: 'keyboard', screenshot: 'screenshot',
  window: 'window', trash: 'trash', 'stop-fill': 'stop', play: 'play',
  'paper-plane': 'send', warning: 'warning', 'wifi-off': 'wifi-off', wifi: 'wifi',
  'chevron-down': 'chev-down', 'chevron-up': 'chev-up', 'chevron-right': 'chev-right',
  check: 'check', inspect: 'inspect', 'right-up': 'right-up',
  copy: 'copy', 'wrap-fill': 'wrap', 'nowrap-fill': 'nowrap',
}));

function upstreamGlyph(svg) {
  return svg?.dataset.icon?.replace(/^dsw-icon-/, '').replace(/(?:-outline)?-(?:regular|medium)$/, '');
}

// An expanded DisclosureRow unmounts its action SVG. Keep the identity on
// that specific leading seat, never in a global cache keyed by a call id.
export function workIcon({activity, tool, program, glyph, previous}) {
  if (activity !== undefined) return processIcons.get(activity) || 'tool';
  if (program) {
    if (glyph === 'sparkle') return 'message';
    return glyphs.get(glyph) || previous || 'hub';
  }
  if (tool === 'cua') {
    if (['cursor', 'keyboard', 'screenshot', 'window'].includes(glyph)) return glyph;
    return previous || 'monitor';
  }
  return toolByName.get(tool) || glyphs.get(glyph) || previous || 'tool';
}

const workRow = '[data-process-activity], [data-disclosure-row]';
const accessory = [
  '[data-turn-process] > svg[data-icon]', '[data-turn-trigger] > button > svg[data-icon]',
  '[data-turn-trigger] > button > span:first-child > svg[data-icon]',
  '[data-generation-continuation] > span:first-child > svg[data-icon]',
  '[data-compaction-icon] > svg[data-icon]',
  '[data-chat-flow-kind="inherited-history"] [role="separator"] svg[data-icon]',
  '[data-changed-files] > button[aria-expanded] > svg[data-icon]',
  '[data-presented-files-row] + button[aria-expanded] > svg[data-icon]',
  '[data-tool] [data-code-block-banner] button > svg[data-icon]',
  '[data-tool] [data-web] a > svg:first-child',
  '[data-inspect-scope] button > svg[data-icon*="-inspect-"]',
  '[data-tool] button > svg[data-icon*="-inspect-"]',
  '[data-tool="ask_user_question"] button:not([aria-expanded]) > svg[data-icon*="-question-"]',
  '[data-tool] summary > svg[data-icon*="-chevron-right-"]',
  '[data-has-status] [role="img"] > svg[data-icon]',
  '.timeline-tool-update :is(button,summary) > svg[data-icon]',
  '.timeline-tool-update [data-status] svg[data-icon]',
  '.timeline-tool-update header svg[data-icon]',
  '.timeline-tool-update header strong > svg:first-child',
].join(', ');
const terminalState = '[data-terminal-banner] span[data-state]';
const workTargets = [workRow, accessory, terminalState].join(', ');
const workNS = 'http://www.w3.org/2000/svg';

function setMark(host, role, name) {
  let svg = host.querySelector(':scope > svg[data-ft-work="' + role + '"]');
  if (!svg) {
    svg = document.createElementNS(workNS, 'svg');
    svg.dataset.ftWork = role;
    svg.setAttribute('aria-hidden', 'true');
    host.append(svg);
  }
  const href = '#ft-work-' + name;
  if (!svg.firstElementChild) svg.append(document.createElementNS(workNS, 'use'));
  if (svg.firstElementChild.getAttribute('href') !== href) svg.firstElementChild.setAttribute('href', href);
  if (svg.dataset.ftGlyph !== name) svg.dataset.ftGlyph = name;
  return svg;
}

function paintRow(row) {
  const seat = row.firstElementChild;
  if (!seat || !row.parentElement?.parentElement?.parentElement) return;
  const source = seat.querySelector('svg[data-icon]');
  // A group exposes its action directly. For a detail the tool container
  // wraps the DisclosureRow root, which also holds the expanded body.
  const owner = row.parentElement.parentElement;
  const card = owner.parentElement;
  const tool = card.dataset.tool;
  const glyph = upstreamGlyph(source);
  const previous = seat.querySelector(':scope > [data-ft-work="action"]')?.dataset.ftGlyph;
  let name;
  if (row.hasAttribute('data-process-activity')) name = workIcon({activity: row.dataset.processActivity});
  else if (card.dataset.variant === 'think') name = 'think';
  else if (card.dataset.sample === 'bash') name = 'command';
  else if (card.hasAttribute('data-team-command')) name = 'users';
  else if (card.closest('[data-chat-flow-kind="compaction"], [data-chat-flow-kind="manual-compaction"]')) name = 'compress';
  else if (owner.classList.contains('timeline-tool-update')) name = 'timeline';
  else if (seat.querySelector('[data-context-recall-icon]')) name = 'session';
  else name = workIcon({
    tool, program: card.hasAttribute('data-program-call'),
    glyph: glyph === 'chevron-up' ? undefined : glyph,
    previous: glyph === 'chevron-up' ? previous : undefined,
  });
  setMark(seat, 'action', name);
  if (!row.hasAttribute('data-ft-work-row')) row.dataset.ftWorkRow = '';
  const toggle = row.hasAttribute('aria-expanded') ? row : seat;
  if (!toggle.hasAttribute('aria-expanded')) {
    seat.querySelector(':scope > [data-ft-work="arrow"]')?.remove();
    row.removeAttribute('data-ft-expand');
    return;
  }
  const open = toggle.getAttribute('aria-expanded') === 'true';
  if (row.dataset.ftExpand !== String(open)) row.dataset.ftExpand = String(open);
  setMark(seat, 'arrow', open ? 'chev-up' : 'chev-down');
}

// Preserve each control's hit target, accessible name, rotation and enabled state.
function paintAccessory(svg) {
  let name = glyphs.get(upstreamGlyph(svg));
  if (svg.parentElement.matches('[data-compaction-icon="context"]')) name = 'compress';
  if (svg.matches('[data-web] a > svg:first-child')) name = 'globe';
  if (svg.matches('.timeline-tool-update header strong > svg:first-child')) name = 'timeline';
  if (!name) return;
  let use = svg.querySelector(':scope > [data-ft-work="control"]');
  if (!use) {
    use = document.createElementNS(workNS, 'use');
    use.dataset.ftWork = 'control';
    svg.append(use);
  }
  const href = '#ft-work-' + name;
  if (use.getAttribute('href') !== href) use.setAttribute('href', href);
}

const workStyle = `
[data-conversation-region="chat"] {
  --ft-work-size: calc(16px + var(--dsh-content-font-delta, 0px));
  --ft-work-hot: color-mix(in srgb, var(--ft-accent-link, currentColor) 28%, var(--dsw-alias-label-secondary, currentColor));
  --ft-work-roll: color-mix(in srgb, var(--ft-accent-link, currentColor) 5%, transparent);
}
[data-ft-work-row] > :first-child > :not([data-ft-work]),
svg:has(> [data-ft-work="control"]) > :not([data-ft-work]) { display: none !important; }
[data-terminal-banner] [data-state="done"]:has(> [data-ft-work="done"])::after { content: none; }
[data-terminal-banner] svg[data-ft-work="done"] {
  position: absolute;
  inset: -1px;
  width: 12px;
  height: 12px;
  color: var(--ft-work-hot);
  pointer-events: none;
}
[data-ft-work-row] {
  box-sizing: border-box;
  padding-inline: 2px !important;
  border-radius: 5px;
}
[data-ft-work-row] > :first-child {
  position: relative;
  width: var(--ft-work-size) !important;
  height: var(--ft-work-size) !important;
  container-type: inline-size;
}
[data-ft-work-row] svg[data-ft-work="action"] {
  flex: none;
  width: calc(var(--ft-work-size) + 4px) !important;
  height: calc(var(--ft-work-size) + 4px) !important;
  margin: -2px;
  pointer-events: none;
}
@container (width <= 14px) {
  svg[data-ft-work="action"] { --ft-pen: 1.52; --ft-scaled-pen: 1.95; }
}
/* Keep the icon and toggle in the same seat so the label never moves. */
[data-ft-work-row] > :first-child > svg[data-ft-work="arrow"] {
  position: absolute;
  inset: 0;
  margin: auto;
  width: var(--ft-work-size);
  height: var(--ft-work-size);
  opacity: 0;
  pointer-events: none;
}
[data-ft-expand]:is(:hover,:focus-visible,:has(> button:focus-visible),[data-ft-expand="true"]) > :first-child > [data-ft-work="action"] {
  opacity: 0;
}
[data-ft-expand]:is(:hover,:focus-visible,:has(> button:focus-visible),[data-ft-expand="true"]) > :first-child > [data-ft-work="arrow"] {
  opacity: 1;
}
[data-tool] summary > svg:has(> [data-ft-work="control"]) { order: 1; }
/* Only the pointed or keyboard-focused row gets a wash. An open row
   keeps its arrow and quiet tint without leaving a block of selected rows. */
[data-conversation-region="chat"] :is(
  [data-ft-work-row], [data-turn-trigger] > button, [data-compaction-seq]:enabled,
  [data-turn-process]:enabled, [data-subcalls-omitted],
  button:has(> svg > [data-ft-work="control"]), summary:has(> svg > [data-ft-work="control"])
):is(:hover,:focus-visible,:has(> button[aria-expanded]:focus-visible)) {
  background-color: var(--ft-work-roll);
  --ft-frame-opacity: .74;
}
[data-ft-work-row]:is(:hover,:focus-visible,:has(:focus-visible),[data-ft-expand="true"]) svg[data-ft-work],
[data-subcalls-omitted]:is(:hover,:focus-visible) svg[data-ft-work],
:is(button,summary,a):is(:hover,:focus-visible,[aria-expanded="true"]) svg:has(> [data-ft-work="control"]) {
  color: var(--ft-work-hot);
}
[data-ft-work-row][data-process-activity] { padding-bottom: 0 !important; }
[data-ft-work-row][data-process-activity][aria-expanded="true"] { margin-bottom: 8px; }
/* The checkpoint opens a separate view. Keep its action in the first slot
   and lay out the existing right arrow between the title and summary. */
[data-conversation-region="chat"] [data-compaction-seq] > :first-child { display: contents; }
[data-compaction-seq] [data-compaction-icon="context"] {
  opacity: 1 !important;
  margin-inline-end: 6px;
}
[data-compaction-seq] [data-compaction-icon="open"] { order: 1; margin-inline-start: 3px; }
[data-compaction-seq] > :nth-child(n+3) { order: 2; }
[data-compaction-seq] [data-compaction-icon="open"] svg { width: 12px; height: 12px; }
[data-conversation-region="chat"] [data-compaction-icon="context"] svg,
[data-turn-trigger] > button > span:first-child svg,
[data-generation-continuation] > span:first-child svg {
  width: calc(var(--ft-work-size) + 4px);
  height: calc(var(--ft-work-size) + 4px);
  margin: -2px;
}
[data-conversation-region="chat"] [data-turn-trigger] > button {
  display: grid;
  grid-template-columns: var(--ft-work-size) minmax(0, 1fr) auto;
}
[data-turn-trigger] > button > :is(span:first-child, svg) {
  grid-area: 1 / 1;
  display: inline-flex;
  justify-self: center;
  align-self: center;
}
[data-turn-trigger] > button > svg { opacity: 0; }
[data-turn-trigger] > button:is(:hover,:focus-visible,[aria-expanded="true"]) > span:first-child { opacity: 0; }
[data-turn-trigger] > button:is(:hover,:focus-visible,[aria-expanded="true"]) > svg { opacity: 1; }
/* Draw one guide under the outer group icon only. Flat and nested rows
   keep the full width of their own content area. */
[data-step-process]:not([data-group-expanded-mode], [data-step-process] [data-step-process]):has(> div > [data-process-activity][data-ft-expand="true"]) > [data-step-process-body] {
  margin-inline-start: calc(1.5px + var(--ft-work-size) / 2);
  border-inline-start: 1px solid color-mix(in srgb, var(--ft-work-hot) 36%, transparent);
  padding-inline-start: calc(3.5px + var(--ft-work-size) / 2);
}
[data-turn-trigger] > button[aria-expanded="true"] + div { padding-inline-start: 16px; }
[data-chat-call-id] > div:has(> [data-subcalls]),
[data-program-call] > div > [data-disclosure-header] + div {
  margin-inline-start: 0;
  padding-inline-start: 0;
  border-inline-start: 0;
}
[data-disclosure-header]:has(> [data-ft-expand="true"]) + :is(div,pre),
[data-disclosure-header]:has(> [data-ft-expand="true"]) + div > div,
[data-disclosure-header]:has(> [data-ft-expand="true"]) + div > div > .md-code-block {
  margin-inline: 0;
  max-width: 100%;
}
[data-variant="think"] [data-disclosure-header] + div,
[data-retry-row] [data-disclosure-header] + div { padding-inline-start: 0; }
@media (prefers-reduced-motion: no-preference) {
  :is(svg[data-ft-work], svg:has(> [data-ft-work="control"])) { transition: color 100ms ease, opacity 100ms ease; }
}
@media (forced-colors: active) {
  html[data-ft-theme] [data-conversation-region="chat"] { --ft-work-hot: CanvasText; --ft-work-roll: transparent; }
}
`;

export function mountWorkIcons() {
  const sprite = document.createElementNS(workNS, 'svg');
  sprite.setAttribute('aria-hidden', 'true');
  sprite.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden';
  sprite.innerHTML = workSymbols;
  const style = document.createElement('style');
  style.textContent = workStyle;
  document.head.append(style);
  document.body.append(sprite);

  function paint(target) {
    if (!target.isConnected || !target.closest('[data-conversation-region="chat"]')) return;
    if (target.matches(workRow)) paintRow(target);
    else if (target.matches(terminalState)) {
      if (target.dataset.state === 'done') setMark(target, 'done', 'check');
      else target.querySelector(':scope > [data-ft-work="done"]')?.remove();
    } else paintAccessory(target);
  }
  function collect(root, targets) {
    if (root.nodeType !== 1 || root.hasAttribute('data-ft-work')) return;
    if (root.matches(workTargets)) targets.add(root);
    for (const target of root.querySelectorAll(workTargets)) targets.add(target);
  }
  const observer = new MutationObserver(records => {
    const targets = new Set();
    for (const record of records) {
      const row = record.target.closest(workRow);
      if (row) targets.add(row);
      if (record.target.matches(accessory) || record.target.matches(terminalState)) targets.add(record.target);
      if (record.attributeName === 'data-state') continue;
      if (record.type === 'attributes') collect(record.target, targets);
      else for (const node of record.addedNodes) collect(node, targets);
    }
    targets.forEach(paint);
  });
  observer.observe(document.body, {
    childList: true, subtree: true, attributes: true,
    attributeFilter: ['data-process-activity', 'data-tool', 'data-program-call', 'data-icon', 'aria-expanded', 'data-state'],
  });
  document.querySelectorAll(workTargets).forEach(paint);
  return () => {
    observer.disconnect();
    style.remove();
    sprite.remove();
    document.querySelectorAll('[data-ft-work]').forEach(node => node.remove());
    for (const row of document.querySelectorAll('[data-ft-work-row]')) {
      row.removeAttribute('data-ft-work-row');
      row.removeAttribute('data-ft-expand');
    }
  };
}
