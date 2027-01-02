import React from 'react'
import {FileText} from '@phosphor-icons/react'

/**
 * @typedef {{
 *   size?: number,
 *   weight?: string,
 *   className?: string,
 *   role?: string,
 *   'aria-hidden'?: boolean | 'true' | 'false',
 *   'aria-label'?: string,
 *   [key: string]: any
 * }} IconProps
 */

// Original SVG glyphs calibrated for 14–21px desktop density and light/dark themes.
// Every icon uses a 24x24 optical frame, currentColor, and a scoped .ft-ic class
// so graph canvas SVGs, host elements, and BlockNote icons are never affected.
function glyph(size, className, rest, strokeWidth, children) {
  const {
    ['aria-hidden']: ariaHidden,
    ['aria-label']: ariaLabel,
    role,
    weight: _weight,
    mirrored: _mirrored,
    ...other
  } = rest
  const decorative = ariaHidden !== undefined ? ariaHidden : !ariaLabel
  return <svg
    width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round"
    focusable="false" aria-hidden={decorative || undefined}
    aria-label={ariaLabel} role={role || (ariaLabel ? 'img' : undefined)}
    className={className ? 'ft-ic ' + className : 'ft-ic'} {...other}>
    {children}
  </svg>
}

// Calibrate stroke thickness slightly heavier below 16px so 1x Windows DPI edges stay crisp.
const strokeFor = (size, base = 1.75) => size <= 15 ? +(base + 0.15).toFixed(2) : size >= 24 ? +(base - 0.15).toFixed(2) : base
const filled = weight => weight === 'fill'
const tinted = weight => weight === 'duotone'

// Host rail 20px entry: uses host #appRail .app-rail-glyph outline/solid crossfade grammar (Plan B bound volume).
export function KnowledgeRailGlyph() {
  return <span className="app-rail-glyph" aria-hidden="true">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" focusable="false">
      <path d="M6.4 3.8h11.1A1.6 1.6 0 0 1 19.1 5.4v13.2a1.6 1.6 0 0 1-1.6 1.6H6.4a2.2 2.2 0 0 1-2.2-2.2V6a2.2 2.2 0 0 1 2.2-2.2Z"/>
      <path d="M8.5 3.9v16.2M11.5 8.4h4.5M11.5 11.8h3.1"/>
    </svg>
    <svg className="app-rail-solid" viewBox="0 0 24 24" fill="currentColor" stroke="none" focusable="false">
      <path fillRule="evenodd" d="M6.4 3.5h11.1A1.6 1.6 0 0 1 19.1 5.1v13.8a1.6 1.6 0 0 1-1.6 1.6H6.4A2.5 2.5 0 0 1 3.9 18V6a2.5 2.5 0 0 1 2.5-2.5Zm1.7 2v13h1.45v-13H8.1Zm3.1 2.4h5.1v1.45h-5.1V7.9Zm0 3.2h3.5v1.45h-3.5V11.1Z"/>
    </svg>
  </span>
}

// 1. Knowledge book (Plan B bound volume — reading tab, empty state, return-to-reading)
export function KnowledgeBookIcon({size = 17, weight = 'regular', className = '', ...rest}) {
  if (filled(weight)) {
    return glyph(size, className, rest, 0,
      <path fill="currentColor" stroke="none" fillRule="evenodd"
        d="M6.4 3.5h11.1A1.6 1.6 0 0 1 19.1 5.1v13.8a1.6 1.6 0 0 1-1.6 1.6H6.4A2.5 2.5 0 0 1 3.9 18V6a2.5 2.5 0 0 1 2.5-2.5Zm1.7 2v13h1.45v-13H8.1Zm3.1 2.4h5.1v1.45h-5.1V7.9Zm0 3.2h3.5v1.45h-3.5V11.1Z"/>
    )
  }
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    {tinted(weight) && <path className="ft-ic-tint" fill="currentColor" stroke="none"
      d="M6.4 3.8h11.1A1.6 1.6 0 0 1 19.1 5.4v13.2a1.6 1.6 0 0 1-1.6 1.6H6.4a2.2 2.2 0 0 1-2.2-2.2V6a2.2 2.2 0 0 1 2.2-2.2Z"/>}
    <path d="M6.4 3.8h11.1A1.6 1.6 0 0 1 19.1 5.4v13.2a1.6 1.6 0 0 1-1.6 1.6H6.4a2.2 2.2 0 0 1-2.2-2.2V6a2.2 2.2 0 0 1 2.2-2.2Z"/>
    <path d="M8.5 3.9v16.2M11.5 8.4h4.5M11.5 11.8h3.1"/>
  </>)
}

// Library scope switcher (case vs general vault) — two-drawer archival cabinet (confirmed)
export function LibraryVaultIcon({size = 18, weight = 'duotone', className = '', ...rest}) {
  if (filled(weight)) {
    return glyph(size, className, rest, 0, <>
      <path fill="currentColor" stroke="none" fillRule="evenodd"
        d="M5.8 3.6h12.4a2.2 2.2 0 0 1 2.2 2.2v5.4H3.6V5.8a2.2 2.2 0 0 1 2.2-2.2Zm3.9 3.2a.85.85 0 0 0 0 1.7h4.6a.85.85 0 0 0 0-1.7H9.7Z"/>
      <path fill="currentColor" stroke="none" fillRule="evenodd"
        d="M3.6 12.8h16.8v5.4a2.2 2.2 0 0 1-2.2 2.2H5.8a2.2 2.2 0 0 1-2.2-2.2v-5.4Zm6.1 2.9a.85.85 0 0 0 0 1.7h4.6a.85.85 0 0 0 0-1.7H9.7Z"/>
    </>)
  }
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    <rect x="4" y="3.8" width="16" height="16.4" rx="2.2" className="ft-ic-tint" fill="currentColor" stroke="none"/>
    <rect x="4" y="3.8" width="16" height="16.4" rx="2.2"/>
    <path d="M4 12h16"/>
    <path d="M9.6 7.9h4.8M9.6 16.1h4.8"/>
  </>)
}

// All items collection — rounded 2x2 grid (confirmed, distinct from LibraryVault and OriginalDocs)
export function AllItemsIcon({size = 17, weight = 'regular', className = '', ...rest}) {
  if (filled(weight)) {
    return glyph(size, className, rest, 0, <>
      <rect x="4" y="4" width="7" height="7" rx="1.8" fill="currentColor" stroke="none"/>
      <rect x="13" y="4" width="7" height="7" rx="1.8" fill="currentColor" stroke="none"/>
      <rect x="4" y="13" width="7" height="7" rx="1.8" fill="currentColor" stroke="none"/>
      <rect x="13" y="13" width="7" height="7" rx="1.8" fill="currentColor" stroke="none"/>
    </>)
  }
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    <rect x="4.2" y="4.2" width="6.6" height="6.6" rx="1.5" className="ft-ic-tint" fill="currentColor" stroke="none"/>
    <rect x="4.2" y="4.2" width="6.6" height="6.6" rx="1.5"/>
    <rect x="13.2" y="4.2" width="6.6" height="6.6" rx="1.5"/>
    <rect x="4.2" y="13.2" width="6.6" height="6.6" rx="1.5"/>
    <rect x="13.2" y="13.2" width="6.6" height="6.6" rx="1.5"/>
  </>)
}

// 2. Original documents (Plan B clamped dossier board — transparent clip, works on all themes/selections)
export function OriginalDocsIcon({size = 17, weight = 'regular', className = '', ...rest}) {
  if (filled(weight)) {
    return glyph(size, className, rest, 0,
      <path fill="currentColor" stroke="none" fillRule="evenodd"
        d="M9.4 3.2h5.2a1.5 1.5 0 0 1 1.5 1.5v.5h1.8a2 2 0 0 1 2 2v11.6a2 2 0 0 1-2 2H6.1a2 2 0 0 1-2-2V7.2a2 2 0 0 1 2-2h1.8v-.5a1.5 1.5 0 0 1 1.5-1.5Zm0 1.8v1.3h5.2V5H9.4ZM8.2 11.1h7.6v1.5H8.2v-1.5Zm0 3.4h5.1V16H8.2v-1.5Z"/>
    )
  }
  return glyph(size, className, rest, strokeFor(size, 1.7), <>
    <path className="ft-ic-tint" fill="currentColor" stroke="none"
      d="M6.3 5.5h11.4a1.8 1.8 0 0 1 1.8 1.8v11.3a1.8 1.8 0 0 1-1.8 1.8H6.3a1.8 1.8 0 0 1-1.8-1.8V7.3a1.8 1.8 0 0 1 1.8-1.8Z"/>
    <path d="M8.6 5.5H6.3a1.8 1.8 0 0 0-1.8 1.8v11.3a1.8 1.8 0 0 0 1.8 1.8h11.4a1.8 1.8 0 0 0 1.8-1.8V7.3a1.8 1.8 0 0 0-1.8-1.8h-2.3"/>
    <rect x="8.6" y="3.5" width="6.8" height="3.6" rx="1.1"/>
    <path d="M8.4 11.8h7.2M8.4 15.1h4.8"/>
  </>)
}

// Summary page type — rounded summary card with top-right synthesis sparkle (confirmed)
export function SummaryEntryIcon({size = 15, weight = 'duotone', className = '', ...rest}) {
  if (filled(weight)) {
    return glyph(size, className, rest, 0, <>
      <path fill="currentColor" stroke="none" fillRule="evenodd"
        d="M6.2 4.2h6.1a4.7 4.7 0 0 0 7.9 4.5v8.7a2.4 2.4 0 0 1-2.4 2.4H6.2a2.4 2.4 0 0 1-2.4-2.4V6.6a2.4 2.4 0 0 1 2.4-2.4Zm1.4 6.4v1.5h6.6v-1.5H7.6Zm0 3.6v1.5h8.6v-1.5H7.6Z"/>
      <path fill="currentColor" stroke="none" d="M17.6 2.8l.95 2.35 2.35.95-2.35.95-.95 2.35-.95-2.35-2.35-.95 2.35-.95.95-2.35Z"/>
    </>)
  }
  return glyph(size, className, rest, strokeFor(size, 1.7), <>
    <path className="ft-ic-tint" fill="currentColor" stroke="none"
      d="M6.2 4.2h6.3v5.8h7.7v7.4a2.4 2.4 0 0 1-2.4 2.4H6.2a2.4 2.4 0 0 1-2.4-2.4V6.6a2.4 2.4 0 0 1 2.4-2.4Z"/>
    <path d="M12.4 4.2H6.2a2.4 2.4 0 0 0-2.4 2.4v10.8a2.4 2.4 0 0 0 2.4 2.4h11.6a2.4 2.4 0 0 0 2.4-2.4v-5.6"/>
    <path d="M7.6 11.4h6.4M7.6 15h8.6"/>
    <path fill="currentColor" stroke="none" d="M17.6 3.2l.9 2.2 2.2.9-2.2.9-.9 2.2-.9-2.2-2.2-.9 2.2-.9.9-2.2Z"/>
  </>)
}

// 3a. Quote / cite passage — crisp corner-bracket quotation frame 「≡」 matching SourceTraceIcon (confirmed)
export function QuoteCiteIcon({size = 16, weight = 'regular', className = '', ...rest}) {
  const sw = filled(weight) ? strokeFor(size, 2.0) : strokeFor(size, 1.75)
  return glyph(size, className, rest, sw, <>
    <path d="M4.5 9.5V5.5h4.2M19.5 14.5v4h-4.2"/>
    <path d="M8.2 10.5h7.6M8.2 14h5.2"/>
  </>)
}

// 3b. Trace back to original source (Plan B corner-bracket quotation frame 「≡」)
export function SourceTraceIcon({size = 15, weight = 'regular', className = '', ...rest}) {
  const sw = filled(weight) ? strokeFor(size, 2.05) : strokeFor(size, 1.8)
  return glyph(size, className, rest, sw, <>
    <path d="M4.2 9.4V5.3a.8.8 0 0 1 .8-.8h4.2M19.8 14.6v4.1a.8.8 0 0 1-.8.8h-4.2"/>
    <path d="M7.8 10.2h8.4M7.8 14h5.6"/>
  </>)
}

// Open original in side-by-side comparison pane — airy open-corner box with widened arrow clearance (confirmed & polished)
export function SourceJumpIcon({size = 14, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.85), <>
    <path d="M10.2 5.4H6.5A2.2 2.2 0 0 0 4.3 7.6v10a2.2 2.2 0 0 0 2.2 2.2h10a2.2 2.2 0 0 0 2.2-2.2v-3.7"/>
    <path d="M11.6 12.4 19.8 4.2"/>
    <path d="M14.8 4.2h5v5"/>
  </>)
}

// 4. Knowledge graph — airy 3-node open citation arc (confirmed, ultra-crisp at 17px)
export function KnowledgeGraphIcon({size = 17, weight = 'regular', className = '', ...rest}) {
  if (filled(weight)) {
    return glyph(size, className, rest, strokeFor(size, 1.8), <>
      <path d="M7.1 13.7 10.5 9.6M13.9 9.6l3.2 4.1"/>
      <circle cx="5.4" cy="15.8" r="2.7" fill="currentColor" stroke="none"/>
      <circle cx="12" cy="7.6" r="3.0" fill="currentColor" stroke="none"/>
      <circle cx="18.6" cy="15.8" r="2.7" fill="currentColor" stroke="none"/>
    </>)
  }
  return glyph(size, className, rest, strokeFor(size, 1.8), <>
    <path d="M7.0 13.8 10.4 9.7M13.6 9.7l3.4 4.1"/>
    <circle cx="12" cy="7.6" r="2.7" className="ft-ic-tint" fill="currentColor" stroke="none"/>
    <circle cx="5.4" cy="15.8" r="2.4"/>
    <circle cx="12" cy="7.6" r="2.7"/>
    <circle cx="18.6" cy="15.8" r="2.4"/>
  </>)
}

// 5. Pending verification — chamfered octagon caution seal (distinct from ordinary circles even without color)
export function ReviewPendingIcon({size = 17, weight = 'regular', className = '', ...rest}) {
  const oct = 'M8.8 3.6h6.4c.5 0 1 .2 1.35.55l3.3 3.3c.35.35.55.85.55 1.35v6.4c0 .5-.2 1-.55 1.35l-3.3 3.3c-.35.35-.85.55-1.35.55H8.8c-.5 0-1-.2-1.35-.55l-3.3-3.3a1.9 1.9 0 0 1-.55-1.35V8.8c0-.5.2-1 .55-1.35l3.3-3.3c.35-.35.85-.55 1.35-.55Z'
  if (filled(weight)) {
    return glyph(size, className, rest, 0,
      <path fill="currentColor" stroke="none" fillRule="evenodd"
        d={`${oct} M11.1 7.7v5.4h1.8V7.7h-1.8Zm.9 9.5a1.15 1.15 0 1 0 0-2.3 1.15 1.15 0 0 0 0 2.3Z`}/>
    )
  }
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    <path className="ft-ic-tint" fill="currentColor" stroke="none" d={oct}/>
    <path d={oct}/>
    <path d="M12 8.2v4.6"/>
    <circle cx="12" cy="16" r="1.1" fill="currentColor" stroke="none"/>
  </>)
}

// Original byte-hash integrity seal — rounded hex with exact-match bars (=), NOT a "conclusion verified" shield
/** @param {IconProps} props */
export function OriginalHashIcon({size = 15, weight = 'duotone', className = '', ...rest}) {
  const hex = 'M11.15 3.45a1.7 1.7 0 0 1 1.7 0l6.25 3.6c.53.3.85.87.85 1.48v6.94c0 .61-.32 1.18-.85 1.48l-6.25 3.6a1.7 1.7 0 0 1-1.7 0l-6.25-3.6a1.7 1.7 0 0 1-.85-1.48V8.53c0-.61.32-1.18.85-1.48l6.25-3.6Z'
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    <path className="ft-ic-tint" fill="currentColor" stroke="none" d={hex}/>
    <path d={hex}/>
    <path d="M8.6 10.3h6.8M8.6 13.7h6.8"/>
  </>)
}

// Local OCR / scan recognition frame with active scan beam (confirmed)
export function ScanOcrIcon({size = 14, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    <path d="M4.2 8.2V6A1.8 1.8 0 0 1 6 4.2h2.2M15.8 4.2H18A1.8 1.8 0 0 1 19.8 6v2.2M19.8 15.8V18A1.8 1.8 0 0 1 18 19.8h-2.2M8.2 19.8H6A1.8 1.8 0 0 1 4.2 18v-2.2"/>
    <path d="M3.6 12h16.8"/>
    <path d="M8.5 8.5h7M8.5 15.5h5" strokeWidth={strokeFor(size, 1.45)} opacity="0.72"/>
  </>)
}

// Version snapshots / history — vertical two-node version timeline (confirmed, distinct from Clock "recent")
export function VersionHistoryIcon({size = 16, weight = 'regular', className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.7), <>
    <path d="M6.8 9.2v5.6"/>
    <circle cx="6.8" cy="6.6" r="2.4" fill="currentColor" stroke="none"/>
    <circle cx="6.8" cy="17.2" r="2.2" fill={filled(weight) ? 'currentColor' : 'none'}/>
    <path d="M12.2 6.6h7.4M12.2 12h5.2M12.2 17.2h7.4"/>
  </>)
}

// 6. Left sidebar collapse/expand (confirmed mirrored Plan B |<- / |-> matching right inspector ->| / <-|)
export function PaneSidebarCollapseIcon({size = 17, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.8), <>
    <path d="M5.4 4.8v14.4"/>
    <path d="M18.8 12H9.6m3.7-3.7L9.6 12l3.7 3.7"/>
  </>)
}

export function PaneSidebarExpandIcon({size = 17, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.8), <>
    <path d="M5.4 4.8v14.4"/>
    <path d="M9.4 12h9.2m-3.7-3.7 3.7 3.7-3.7 3.7"/>
  </>)
}

export function PaneListIcon({size = 17, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.75), <>
    <path className="ft-ic-tint" fill="currentColor" stroke="none"
      d="M5.7 4.5h5v15h-5a2.5 2.5 0 0 1-2.5-2.5V7a2.5 2.5 0 0 1 2.5-2.5Z"/>
    <rect x="3.2" y="4.5" width="17.6" height="15" rx="2.5"/>
    <path d="M10.7 4.5v15"/>
    <path d="M5.9 9.2h2.3M5.9 12h2.3M5.9 14.8h2.3" strokeWidth={strokeFor(size, 1.55)}/>
  </>)
}

export function PanePropsCollapseIcon({size = 17, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.8), <>
    <path d="M18.6 4.8v14.4"/>
    <path d="M5.2 12h9.2m-3.7-3.7L14.4 12l-3.7 3.7"/>
  </>)
}

export function PanePropsExpandIcon({size = 17, className = '', ...rest}) {
  return glyph(size, className, rest, strokeFor(size, 1.8), <>
    <path d="M18.6 4.8v14.4"/>
    <path d="M14.6 12H5.4m3.7-3.7L5.4 12l3.7 3.7"/>
  </>)
}

// Unified folded-top file-type icons with crisp readable extension labels (confirmed Refined V2).
function DocBadge({label, size, className, rest}) {
  const fs = label.length >= 4 ? 5.8 : label.length === 3 ? 6.8 : 7.5
  return glyph(size, className, rest, strokeFor(size, 1.7), <>
    <path className="ft-ic-tint" fill="currentColor" stroke="none"
      d="M6.2 3.2h8l4.8 4.8v4H4.6V4.8a1.6 1.6 0 0 1 1.6-1.6Z"/>
    <path d="M4.6 12V4.8a1.6 1.6 0 0 1 1.6-1.6h8l4.8 4.8v4"/>
    <path d="M14 3.4v4.7h4.8"/>
    <text x="12" y="19.6" textAnchor="middle" fill="currentColor" stroke="none"
      fontFamily="system-ui, 'Segoe UI', 'Microsoft YaHei UI', sans-serif"
      fontWeight="800" fontSize={fs} letterSpacing="-0.15">{label}</text>
  </>)
}

export function DocPdfIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="PDF" size={size} className={className} rest={rest}/>
}

export function DocWordIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="DOC" size={size} className={className} rest={rest}/>
}

export function DocSheetIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="XLS" size={size} className={className} rest={rest}/>
}

export function DocSlidesIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="PPT" size={size} className={className} rest={rest}/>
}

export function DocMdIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="MD" size={size} className={className} rest={rest}/>
}

export function DocCsvIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="CSV" size={size} className={className} rest={rest}/>
}

export function DocImageIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="PNG" size={size} className={className} rest={rest}/>
}

export function DocJpgIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="JPG" size={size} className={className} rest={rest}/>
}

export function DocTxtIcon({size = 21, className = '', ...rest}) {
  return <DocBadge label="TXT" size={size} className={className} rest={rest}/>
}

export function DocHtmlIcon({size = 28, className = '', ...rest}) {
  return <DocBadge label="HTML" size={size} className={className} rest={rest}/>
}

const fileIcons = {
  pdf: DocPdfIcon, docx: DocWordIcon, xlsx: DocSheetIcon, pptx: DocSlidesIcon,
  md: DocMdIcon, csv: DocCsvIcon,
  png: DocImageIcon, jpg: DocJpgIcon, jpeg: DocJpgIcon,
  txt: DocTxtIcon, html: DocHtmlIcon
}

// The preflight list also shows rejected files, including unknown extensions.
export const docIconFor = ext => Object.hasOwn(fileIcons,ext) ? fileIcons[ext] : FileText
