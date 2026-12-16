"""Self-contained planning page with inlined previews and a portable answers file."""

from __future__ import annotations

import base64
import hashlib
import html
import io
import math
import re
from pathlib import Path

from va.analysis.assets import AssetCard
from va.answers import DIRECTION_DURATION, follow_duration
from va.core.brief import Brief, Option, Question
from va.creative import clean_note, is_creative

CSS = """
:root{color-scheme:light;--bg:#f7f7f8;--card:#fff;--ink:#1d1d1f;--mute:#6e6e73;--line:#e8e8ed;--accent:#0071e3;--tint:#e8f3ff;--warn:#9b5514}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere;-webkit-font-smoothing:antialiased;display:flex;flex-direction:column;min-height:100dvh}
main,header>div,.bar>div{width:min(810px,92%);margin:auto}
main{padding:34px 0 24px;flex:1}header,.bar{background:white;border-bottom:1px solid var(--line)}
header>div,.bar>div,.heading,.meta,.q>summary,.option{display:flex;align-items:center;gap:12px}
header>div{height:72px}header b{font-size:21px;letter-spacing:-.85px}header span{border-left:1px solid var(--line);padding-left:20px;margin-left:8px;font-size:15px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(23px,3vw,32px);font-weight:620;line-height:1.4}
h2{font-size:17px;font-weight:610}h3{font-size:16px;margin:0 0 6px}
button,textarea,input{font:inherit;color:inherit}button,summary,label.opt,.idea input{cursor:pointer}input{accent-color:var(--accent);flex:none;width:17px;height:17px;margin:4px 0 0}
button{border:0;background:var(--accent);color:white;padding:10px 19px;border-radius:22px;white-space:nowrap;font-weight:550}
button:enabled:hover{background:#0077ed}button:disabled{opacity:.65;cursor:wait}:focus-visible{outline:3px solid #b6e2ff;outline-offset:3px}
textarea[hidden]{display:none}textarea{display:block;width:100%;min-height:46px;outline:none;font:inherit;resize:vertical;background:var(--bg);padding:11px 14px;border-radius:12px;border:1px solid var(--line)}
textarea:focus{background:white;border-color:#b6e2ff;box-shadow:0 0 0 3px #0071e310;outline:none}
textarea::placeholder{color:#797b8d}
.mute,header span,.ev,small{color:var(--mute)}.small,.ev,small{font-size:13px}
.warn,.lo,.mid{color:var(--warn)}.hi{color:#1c6c55}.ev{font-size:12px}
.intro{display:flex;align-items:center;gap:18px}
.intro .cover img{height:76px;width:122px;object-fit:cover;border-radius:13px;margin:0}
.intro h1{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.meta{font-size:14px;color:var(--mute);margin-top:5px;gap:16px;flex-wrap:wrap}
.meta a{color:var(--accent);text-decoration:none}.meta a:hover{text-decoration:underline}.meta .warn{color:var(--warn)}
main:has(#g1)>.intro :is(h1,.cover,a[href="#assets"]),main:has(#g1)>.intro:not(:has(.warn)){display:none}
main:has(#g1)>.intro .meta{margin:0 0 12px}
section,.library{margin-top:22px}
.heading{align-items:baseline;justify-content:space-between;margin:0 0 10px 2px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(235px,100%),1fr));gap:18px}
#g1{margin-top:0}
.surface{background:var(--card);border-radius:18px;box-shadow:0 1px 4px #00000008,0 0 0 1px #00000006}
.reel{display:grid;grid-template-columns:repeat(var(--count),minmax(0,1fr));width:min(100%,calc(175px * var(--count)));margin:auto;gap:0 3px;isolation:isolate}
.reel::before{content:"";grid-row:1;grid-column:1/-1;border-radius:13px;background:#ededf0;z-index:-1;margin:-4px}
.idea{display:contents}
.idea>.opt{grid-row:1;position:relative;border-radius:12px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px;padding:9px 8px;min-width:0;text-align:center;color:#5e5e65;transition:background .16s}
.idea>.opt:hover{background:#00000006}
.idea>.opt:has(:checked){color:var(--ink);background:white;box-shadow:0 2px 7px #0001,0 0 0 1px #00000009}
.opt input{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}
.opt:has(:focus-visible){outline:3px solid #9acbff;outline-offset:1px}
.idea b{font-weight:510;line-height:1.48}.idea>.opt:has(:checked) b{font-weight:600}
.idea>.opt b{margin-block:auto;text-wrap:balance}
.timing{display:flex;align-items:center;max-width:100%}
.timing .tag,.timing .duration{font-size:12px;line-height:1.45}
.timing .tag{color:#0066cc}
.timing .tag:has(+.duration:not(:empty))::after{content:"·";padding-inline:5px;color:#919197}
.timing .duration{overflow:hidden;text-overflow:ellipsis}
.timing .duration:empty{display:none}
.duration{color:var(--mute);font-size:13px;font-variant-numeric:tabular-nums;white-space:nowrap}
.tag{font-size:12px;color:var(--accent);white-space:nowrap}
.story{grid-row:2;grid-column:1/-1;grid-template-columns:minmax(0,1fr);min-width:0;display:none;text-align:center;padding:38px 0 12px}
.idea:has(:checked)>.story,.reel:not(:has(:checked)) .idea:first-child .story{display:grid}
.story:has(>.link),.story:has(>.arrangement:not([open])){grid-template-columns:minmax(0,1fr) auto;align-items:center;column-gap:14px}
.reel:has(.idea:only-child)::before{display:none}
.reel .idea:only-child>.opt{box-shadow:none;color:var(--mute)}
.lead{font-size:clamp(22px,2.45vw,32px);line-height:1.4;font-weight:605;text-wrap:balance;letter-spacing:-.025em;margin:auto}
.plan .summary{font-size:15px;line-height:1.7;margin:0 0 18px;color:var(--ink)}
@media(prefers-reduced-motion:no-preference){
.story>.lead{animation:enter .24s ease-out}
@keyframes enter{from{opacity:.25;transform:translateY(4px)}}
}
details>summary{cursor:pointer;list-style:none;display:flex;align-items:center;gap:10px}summary::-webkit-details-marker{display:none}
summary::after{content:"";width:7px;height:7px;flex:none;margin:0 4px 3px 2px;border-bottom:1.5px solid #818188;border-right:1.5px solid #818188;transform:rotate(45deg)}
details[open]>summary::after{transform:rotate(225deg);margin-top:5px}
.arrangement>summary{margin:4px auto 0;justify-content:center;width:fit-content;min-height:44px;font-size:14px;color:var(--accent);border-radius:8px;gap:6px}
.arrangement>summary::after{border-color:currentColor}
.arrangement>summary:hover{color:var(--ink)}
.plan{text-align:left;padding:6px 0 10px;font-size:14px;line-height:1.65}
.opening{background:var(--bg);border-radius:12px;padding:13px 16px;margin-bottom:16px}
.plan p{margin-top:4px;color:#55555b}
.sequence{list-style:none;padding:0;margin:0 0 18px 4px}
.sequence li{position:relative;border-left:1px solid #d9d9df;padding:0 0 14px 19px}
.sequence li:last-child{border-color:transparent;padding-bottom:0}
.sequence li::before{content:"";position:absolute;top:8px;left:-4px;width:7px;height:7px;border-radius:50%;background:#adadb5;box-shadow:0 0 0 4px white}
.sequence li>div{display:flex;gap:10px;align-items:baseline}
.sequence p{margin-top:2px}
.sound{display:grid;grid-template-columns:auto minmax(0,1fr);gap:6px 16px;margin:0 0 8px;border-top:1px solid var(--line);padding-top:14px;color:#55555b}
.sound dt{color:var(--mute)}.sound dd{margin:0}
.question-list,.library,#preferences{padding:0 22px}
#q:has(.tools)+.library{margin-top:0;border-radius:0 0 18px 18px;box-shadow:none}
.q+.q,.library>details+details,#note+details{border-top:1px solid var(--line)}
.q>summary,.library>details>summary,#preferences>summary{padding:15px 0;font-size:15px}
.q{position:relative}.q .text{font-weight:540;flex:1}
.question-list .q[open]>summary{padding-right:40px}
.question-list .q[open]>summary::after{display:none}
.q .value{color:var(--accent);max-width:39%;text-overflow:ellipsis;white-space:nowrap;overflow:hidden}
.q[open] .value,.tools .value,.tools .current{display:none}
.choices{padding:0 0 18px}.choices textarea{margin-top:10px}
.replies{display:flex;flex-direction:column;gap:4px;align-items:flex-start}
.replies .option,.write{position:relative;border-radius:11px;font-size:14px;line-height:1.5;padding:10px 14px;background:var(--bg);font-weight:400;max-width:100%}
.replies .option{width:100%;padding-right:36px}
.replies .option:hover,.write:enabled:hover{background:#ededf1}
.replies .option:has(:checked),.write[aria-expanded=true]{background:var(--tint);color:#005dbd}
.replies .option:has(:checked)::after,.studio dialog.detail .write[aria-expanded=true]::after{content:"";width:6px;height:11px;transform:rotate(45deg);border-bottom:2px solid;border-right:2px solid;position:absolute;right:16px;top:13px}
.replies.compact{flex-flow:row wrap;gap:8px;align-items:center}
.compact .option{width:fit-content;border-radius:22px;padding:10px 16px}
.compact .option:has(:checked){background:var(--accent);color:white}
.compact .option:has(:checked)::after{display:none}
.choices .small{display:block;margin-top:2px}
.timing-hint{margin:10px 0 0 4px;font-size:14px;color:#55555b}
.context,.timing-hint:empty{display:none}
.write{color:var(--accent);background:none;border-radius:22px}
.reason{font-size:13px;color:var(--mute)}
.reason summary{position:absolute;right:-9px;top:6px;width:40px;height:40px;justify-content:center;border-radius:50%}
.reason summary:hover{color:var(--accent)}
.reason summary::after{display:none}
.reason svg{width:19px;height:19px;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;fill:none}
.reason p{margin:-5px 0 12px;text-wrap:pretty}
#preferences{border-radius:18px 18px 0 0;box-shadow:none}
#preferences>summary{justify-content:space-between}
#adjusted{margin-left:auto;font-size:13px;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.question-list+#preferences{margin-top:20px}
.tools{padding-bottom:15px}
.tools .reason summary{position:static;width:auto;height:auto;padding:8px 0 3px;color:var(--mute);justify-content:start}

.tools .reason summary::after{display:block;width:6px;height:6px}
.tools .reason p{margin:4px 0}

.tools .reason{order:1}
.tools .choices{display:flex;flex-direction:column}
.tools .q>summary{font-weight:400;color:#55555b;border-radius:9px;font-size:14px}
.tools .q>summary .text{font-weight:470}
.tools .q[open]>summary,.tools .q.changed>summary{color:var(--accent)}
.tools .prompt{font-size:14px;margin-bottom:10px;font-weight:520}
.tools .q[open] .choices{padding:10px 0 0}
@supports selector(details::details-content){
.tools{display:flex;gap:4px;align-items:center;flex-wrap:wrap}
.tools .q,.tools .q[open]::details-content{display:contents}
.tools .q:not([open])::details-content{display:none}
.tools .q>summary{padding:10px 14px;gap:5px;background:var(--bg);justify-content:center;flex:1 0 auto}.tools .q>summary .text{flex:initial}
.tools .q>summary::after{display:none}
.tools .q>summary:hover{background:#ececf0}.tools .q[open]>summary{background:var(--tint)}
.tools .choices{order:1;flex:1 1 100%;min-width:0;margin-top:5px}
}
#note{display:flex;align-items:baseline;gap:12px;padding-block:10px}
#note label{font-size:14px;white-space:nowrap;color:#55555b}
#note textarea{background:var(--bg);border-color:transparent;padding:7px 10px;min-height:40px;max-height:11em;resize:none}
#note textarea:hover{background:var(--bg)}
#note textarea:focus{border-color:#b6e2ff}
#q:has(.tools)+.library #note{border-top:1px solid var(--line)}
.library>details>summary{font-weight:500;justify-content:space-between}.library>details>summary .small{font-weight:400;margin-left:auto}
.library>details>div{padding-bottom:15px}
.library>.analysis>summary{font-weight:400;color:#606066}
.analysis>div{font-size:14px;line-height:1.7}
.reading{padding:0;margin:0}
.reading>div{display:grid;grid-template-columns:80px minmax(0,1fr);gap:10px;padding-block:7px}
.reading dt,.analysis time{color:var(--mute)}.reading dd{margin:0;text-wrap:pretty}
.analysis>div>details{margin-top:10px;border-top:1px solid var(--line)}
.analysis>div>details>summary{min-height:44px;justify-content:space-between}
.analysis summary span{margin-left:auto}
.analysis ul{padding-left:20px}.analysis li+li{margin-top:10px}
.card{padding:10px 0}.card p{margin-top:6px}.card h3{font-size:14px}
img.thumb{width:100%;border-radius:12px;display:block;margin-bottom:10px}
.card details{margin-top:8px}.card summary{font-size:14px;color:var(--accent)}
@media(max-width:490px){.reading>div{display:block}.reading dt{font-size:13px;margin-bottom:3px}}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;background:var(--bg);padding:10px;border-radius:8px;overflow:auto}
.bar{position:sticky;bottom:0;border-bottom:0;border-top:1px solid var(--line);z-index:2;padding:11px 0 calc(11px + env(safe-area-inset-bottom))}
.bar>div{justify-content:space-between}.bar span{color:var(--mute);font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar svg{width:17px;height:17px;stroke:currentColor;stroke-width:1.7;fill:none;stroke-linecap:round;stroke-linejoin:round;vertical-align:-3px;margin-right:8px}
.embedded header,.embedded #answer-details,.embedded .download{display:none}.embedded main{padding-top:30px}
.embedded main,.embedded .bar>div{width:min(810px,calc(100% - 48px))}
.embedded h1{font-size:22px}
.embedded .bar button{font-size:14px}
html{scroll-padding-block:15px 90px}
@media(max-width:660px){
header>div{height:60px;gap:8px}header span{padding-left:13px}
main,.bar>div,.embedded main,.embedded .bar>div{width:calc(100% - 32px)}main,.embedded main{padding-top:22px}
.heading{display:block}.meta{font-size:13px;gap:8px}
.intro{gap:12px}.intro .cover img{width:70px;height:70px}.intro h1,.embedded h1{font-size:19px}
section,.library{margin-top:18px}.grid{grid-template-columns:minmax(0,1fr)}
.reel{gap:0 1px;padding:4px}
.idea>.opt{padding:9px 3px;font-size:14px}
.story{padding:30px 0 8px}
.plan{margin:0}.question-list,.library,#preferences{padding:0 16px}.replies.compact{gap:6px}
.compact .option,.write{padding:10px 12px}
.question-list .q>summary{display:grid;grid-template-columns:minmax(0,1fr) 14px;gap:4px;padding:15px 0}
.tools{gap:2px}.tools .q>summary{padding:11px 6px}
#note{padding-block:10px;gap:6px}
.q .value{max-width:100%;grid-column:1;font-size:14px}.question-list .q[open]>summary{grid-template-columns:1fr}
.q>summary::after{grid-column:2;grid-row:1}.bar{padding-top:11px;padding-bottom:calc(11px + env(safe-area-inset-bottom))}.bar span{font-size:13px}
.bar button{font-size:14px;padding:10px 14px}textarea{font-size:16px}
}

/* Use one reading column in Studio. Supporting details live in separate sheets. */
.studio body{--edge:32px;--soft:#f5f5f7;background:var(--bg);padding:clamp(24px,6vh,74px) 24px}
.studio .composer{margin:auto;width:min(688px,100%);background:white;border-radius:24px;padding-inline:var(--edge);box-shadow:0 4px 20px #15162806,0 0 0 1px #15162809}
.studio .composer-title,.studio .bar>div,.studio .sheet-title{display:flex;justify-content:space-between;align-items:center;gap:14px}
.studio .composer-title{padding:21px 0 19px}
.studio .composer-title h2{font-size:21px;letter-spacing:-.4px}
.studio main,.studio .bar>div{width:100%;padding:0;margin:0}
.studio main>.library,.studio #q:not(:has(.question-list)){display:none}
.studio .reel{width:calc(100% - 8px)}
.studio .composer,.studio dialog{text-autospace:normal}
.studio .reel::before{background:#f0f0f2;border-radius:12px}
.studio .idea>.opt{border-radius:9px;font-size:14px;padding:8px 6px}
.studio .idea>.opt:has(:checked){box-shadow:0 1px 4px #0002,0 0 0 1px #00000005}
.studio .story{padding:30px 0;min-height:132px;align-content:center}
.studio .story:has(>.link){padding-inline-start:80px}
.studio .story>button.link{grid-column:2;min-height:44px;font-size:13px;color:#0066cc}
.studio .story>button.link::after{content:"";display:inline-block;width:5px;height:5px;transform:rotate(-45deg);margin:0 2px 2px 5px;border-right:1.5px solid;border-bottom:1.5px solid}
.studio .story:not(:has(.lead)){min-height:0;padding:10px 0}
.studio .lead{font-size:clamp(21px,2vw,26px);line-height:1.5;max-width:21em;letter-spacing:-.02em}
.studio button.link{padding:6px 0;background:transparent;font-size:14px;font-weight:450;line-height:1.5;color:var(--accent);min-height:38px}
.studio button.link:hover{color:#0054aa}
.studio .composer-title .link{color:var(--mute);font-size:14px}
.studio #q{margin:0;width:100%;border-top:1px solid var(--line)}
.studio .question-list{padding:0;box-shadow:none;border-radius:0}
.studio .question-list .q{padding-block:22px 24px}
.studio .question-list .q>summary{display:flex;justify-content:start;padding:0;text-align:left}
.studio .question-list .text{font-size:15px;line-height:1.55;font-weight:550}
.studio .question-list .q .choices{padding:13px 0 0}
.studio .question-list .q:has(.reason)>summary{display:none}
.studio .question-list .q:has(.reason) .choices{padding-top:0}
.studio .question-list .reason summary{position:static;width:fit-content;max-width:100%;height:auto;min-height:34px;margin:-5px 0 9px;gap:7px;border-radius:6px;color:var(--ink)}
.studio .question-list .reason svg{flex:none;width:17px;height:17px;color:#86868b}
.studio .question-list .reason p{margin:0 0 14px;text-wrap:pretty}
.studio .question-list .replies.compact{gap:8px}
.studio .question-list .compact .option,.studio .question-list .compact .write{flex:1 0 auto;justify-content:center;text-align:center;padding:10px 12px;border-radius:11px;color:#333336;background:var(--soft)}
.studio .question-list .compact .option:hover,.studio .question-list .compact .write:hover{background:#eeeef1}
.studio .question-list .compact .option:has(:checked),.studio .question-list .compact .write[aria-expanded=true]{color:#0066cb;background:var(--tint);box-shadow:inset 0 0 0 1.5px var(--accent)}
.studio .question-list .unanswered .text{color:#a6441b}
.studio .unanswered[open]::after{content:"请先选一项，或写下你的想法";display:block;color:#a6441b;margin-top:8px;font-size:13px}
.studio .question-list textarea{margin:12px auto 0}
.studio .bar{background:none;position:static;margin:0;padding:18px 0 22px}
.studio .bar>div{min-height:42px}
.studio .actions button.link{color:#45454a;display:inline-flex;align-items:center;gap:7px}
.studio .actions button svg{width:18px;height:18px;margin:0}
.studio .actions button.link:hover,.studio .actions button.edited,.studio .composer-title .link:hover{color:var(--accent)}
.studio .bar #save{padding:9px 22px;min-height:42px}
.studio #selection{position:absolute;overflow:hidden;clip-path:inset(50%);width:1px;height:1px}
.studio dialog{padding:0 24px 24px;border:none;border-radius:22px;width:min(495px,calc(100% - 28px));max-width:none;margin:auto;max-height:calc(100dvh - 34px);color:var(--ink);background:white;box-shadow:0 18px 90px #16183826;overscroll-behavior:contain}
.studio dialog::backdrop{background:#16192835;backdrop-filter:blur(5px)}
.studio .sheet-title{position:sticky;top:0;background:white;z-index:2;padding:15px 0 14px;gap:10px}
.studio .sheet-title h2{font-size:20px;outline:none;flex:1}
.studio .sheet-title button.link{font-weight:550;font-size:15px}
.studio dialog .analysis>summary,.studio dialog #preferences>summary,.studio .back{display:none}
.studio dialog #preferences{padding:0;box-shadow:none}
.studio dialog .plan{padding:4px 0 0}
.studio dialog #note{display:block;padding:0 0 18px}
.studio dialog #note label{display:block;font-size:13px;color:var(--mute);margin:0 0 6px 2px}
.studio dialog #note textarea{min-height:62px;padding:10px 13px;background:var(--soft)}
.studio dialog .tools{display:block;background:var(--soft);border-radius:14px;padding:0 15px}
.studio dialog .tools .q{display:block}
.studio dialog .tools .q+.q{border-color:#e5e5e8}
.studio dialog .tools .q>summary{display:flex;align-items:center;min-height:48px;padding:10px 0;gap:10px;background:transparent;color:inherit;border-radius:0;text-align:left}
.studio dialog .tools .q>summary:hover{color:var(--accent)}
.studio dialog .tools .text{flex:none;font-size:15px;max-width:50%;font-weight:460}
.studio dialog .tools .q>summary::after{display:block;transform:rotate(-45deg);margin:0 2px 0 0;color:#909096}
.studio dialog .tools .current{display:block;min-width:0;margin-left:auto;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:var(--mute)}
.studio dialog .tools .changed .current{color:var(--accent)}
.studio dialog.detail .back{display:grid;place-items:center;border-radius:50%;width:32px;height:32px;padding:0;background:var(--soft);color:#48484f}
.studio .back::before{content:"";width:8px;height:8px;border-left:2px solid;border-bottom:2px solid;border-radius:1px;transform:rotate(45deg);margin-left:3px}
.studio dialog.detail #note,.studio dialog.detail .tools .q:not([open]),.studio dialog.detail .tools .q>summary{display:none}
.studio dialog.detail .tools{padding:0;background:none}
.studio dialog.detail .tools .q{border:0;border-radius:0}
.studio dialog.detail .tools .q[open] .choices{margin:0;padding:0}
.studio dialog.detail .replies{display:block;background:var(--soft);border-radius:14px;padding:0 15px}
.studio dialog.detail .replies .option,.studio dialog.detail .write{width:100%;margin:0;padding:12px 26px 12px 0;min-height:48px;border-radius:0;font-size:15px;text-align:left;color:var(--ink);background:none}
.studio dialog.detail .replies>*+*{border-top:1px solid #e5e5e8}
.studio dialog.detail .replies .option:hover{color:var(--accent)}
.studio dialog.detail .replies .option:has(:checked){color:var(--accent)}
.studio dialog.detail .replies .option:has(:checked)::after,.studio dialog.detail .write[aria-expanded=true]::after{display:block;top:16px;right:5px}
.studio dialog.detail .write{color:var(--accent)}
.studio dialog.detail .write:hover{color:#0054aa}
.studio dialog.detail .context{display:block;font-size:13px;line-height:1.55;color:var(--mute);margin-top:3px}
.studio dialog.detail .timing-hint{display:none}
.studio dialog.detail .reason{margin-top:6px}
.studio dialog.detail .reason summary{padding:8px 0}
.studio dialog.detail .choices .prompt{font-size:15px}
.studio dialog.detail .replies .option:has(input:focus-visible){outline-offset:-1px}
@media(max-width:660px){
.studio body{padding:0;--edge:20px;background:white}
.studio .composer{padding-block:8px;width:100%;box-shadow:none;border-radius:0}
.studio .composer-title{padding:14px 0 20px}
.studio .composer-title h2{font-size:19px}
.studio .reel{width:100%}
.studio .idea>.opt{padding-inline:3px;font-size:13px}
.studio .story{padding:26px 0;min-height:120px}
.studio .lead{font-size:21px}
.studio .question-list .replies.compact{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
.studio .question-list .compact .option,.studio .question-list .compact .write{width:100%;padding-inline:5px;text-wrap:balance;white-space:normal}
.studio .question-list .q{padding-block:20px}
.studio dialog{padding-inline:18px}
.studio dialog .tools .q>summary{min-height:46px}
}
@media(max-width:540px){
.studio .story:has(>.link){padding-inline-start:0;column-gap:10px}
.studio .story:has(>.link) .lead{font-size:20px}
}
@media(max-width:375px){
.timing .duration{word-spacing:-2px}
.timing .tag:has(+.duration:not(:empty))::after{padding-inline:3px}
}
@media(max-width:355px){
.studio body{--edge:15px}
.studio .question-list .compact .option{font-size:13px}
}
"""

JS = """
'use strict';
const $ = id => document.getElementById(id);
const questions = Array.from(document.querySelectorAll('.q'));
let embedded = false;
try { embedded = parent !== window && location.origin !== 'null' && parent.location.origin === location.origin; } catch {}
if (embedded) {
  document.documentElement.classList.add('embedded');
  const label = $('g1') ? '确认方向' : '确认要求';
  $('submit-label').textContent = label;
  window.addEventListener('message', e => {
    if (e.source !== parent || e.origin !== location.origin || e.data?.type !== 'va-answers-retry') return;
    $('save').disabled = false;
    $('submit-label').textContent = label;
    update();
  });
}
function update() {
  let unanswered = 0;
  for (const q of questions) {
    const picked = q.querySelector('input:checked');
    const text = q.querySelector('textarea').value.trim();
    if (!picked && !text) unanswered++;
    q.querySelector('.value').textContent = text ||
      picked?.closest('label').querySelector('.label').textContent || '请选择';
  }
  if ($('suggestions')) {
    const prefs = Array.from($('preferences').querySelectorAll('.q'));
    const changed = prefs.filter(q => !q.querySelector('input:checked')?.defaultChecked).length;
    $('suggestions').textContent = changed ? '已调整 ' + changed + ' 项' : '已采用 ' + prefs.length + ' 项建议';
  }
  const direction = document.querySelector('input[name=direction]:checked');
  $('selection').textContent = unanswered ? '还有 ' + unanswered + ' 项待确认' :
    direction ? '已选 ' + direction.closest('label').querySelector('b').textContent :
    $('g1') ? '请选择一个方向' : questions.length ? '已填写 ' + questions.length + ' 项' : '';
}
for (const q of questions) {
  const text = q.querySelector('textarea');
  text.addEventListener('input', () => {
    for (const pick of q.querySelectorAll('input')) pick.checked = text.value.trim() ? false : pick.defaultChecked;
    update();
  });
  for (const pick of q.querySelectorAll('input')) pick.addEventListener('change', () => { text.value = ''; update(); });
}
for (const pick of document.querySelectorAll('input[name=direction]')) pick.addEventListener('change', update);
function collect() {
  if ($('save').disabled) return;
  const out = Object.create(null);
  for (const q of questions) {
    const pick = q.querySelector('input:checked');
    const text = q.querySelector('textarea').value.trim();
    if (!pick && !text) {
      openSection(q);
      q.scrollIntoView({block:'center'});
      $('selection').textContent = '这一项请亲自确认';
      return;
    }
    out[q.dataset.id] = {option_id:pick?.value || null, free_text:text || null};
  }
  const note = $('creative-note').value.trim();
  if (note) out.creative_note = note;
  const direction = document.querySelector('input[name=direction]:checked');
  out.direction = direction?.value || null;
  const text = JSON.stringify(out,null,2);
  $('answers').textContent = text;
  if (embedded) {
    if (!direction && $('g1')) { $('g1').scrollIntoView(); $('selection').textContent='请先选一个方向'; return; }
    $('save').disabled = true;
    $('submit-label').textContent = '正在保存…';
    window.parent.postMessage({type:'va-answers',answers:out},location.origin);
    return;
  }
  const url = URL.createObjectURL(new Blob([text],{type:'application/json'}));
  const a = document.createElement('a');
  a.href = url; a.download = 'answers.json';
  document.body.append(a); a.click(); a.remove();
  $('selection').textContent = '已导出回答文件';
  setTimeout(() => URL.revokeObjectURL(url),30000);
}
$('save').onclick = collect;
function openSection(el) {
  for (let section = el; section; section = section.parentElement.closest('details')) section.open = true;
}
for (const a of document.querySelectorAll('.intro a')) a.onclick = () => openSection($(a.hash.slice(1)));
const anchor = $(location.hash.slice(1));
if (anchor?.tagName === 'DETAILS') openSection(anchor);
update();
"""


# Also loaded in the head of verified older reports. Let the original collector
# own the answer format and submission, including retries and standalone export.
ENHANCE_JS = """
document.addEventListener('DOMContentLoaded', () => {
  // Older reports placed the estimate below the opening instead of inside the choice.
  for (const info of document.querySelectorAll('.story-info')) {
    const timing = info.querySelector('.timing');
    if (timing) info.closest('.idea').querySelector('.opt').append(timing);
    const summary = info.querySelector('.arrangement > summary');
    if (summary) summary.textContent = '剧本安排';
    info.replaceWith(...info.childNodes);
  }
  const tools = document.querySelector('.tools');
  const qs = Array.from(document.querySelectorAll('.q[data-field]'));
  const length = qs.find(q => q.dataset.field === 'duration_s');
  const clocks = document.querySelectorAll('.idea .duration[data-original]');
  function refresh() {
    const direction = document.querySelector('.idea input:checked')?.closest('.idea');
    const duration = direction?.querySelector('.duration[data-original]')?.dataset.original;
    const pick = length?.querySelector('input:checked');
    const fixed = length && (pick || length.querySelector('textarea').value.trim()) && pick?.value !== '__direction_duration__';
    const target = fixed ? length.querySelector('.value').textContent : duration;
    // A manual length applies to any direction. Returning to automatic restores each estimate.
    for (const clock of clocks) {
      const value = fixed ? target : clock.dataset.original;
      if (clock.textContent !== value) clock.textContent = value;
      clock.title = value;
    }
    for (const q of qs) {
      const picked = q.querySelector('input:checked');
      const typed = q.querySelector('textarea').value.trim();
      if (typed || picked) q.classList.remove('unanswered');
      const follow = picked?.value === '__direction_duration__';
      const value = follow && duration ? duration : q.querySelector('.value').textContent;
      q.classList.toggle('changed', !!typed || !!picked && !picked.defaultChecked);
      if (tools?.contains(q)) {
        const title = q.querySelector('summary');
        const summary = title.querySelector('.current');
        const short = typed || value.split('：')[0].split('，')[0] || value;
        summary.textContent = follow && duration ? '跟随方向 · ' + duration : short;
        title.title = value;
        title.setAttribute('aria-label', title.querySelector('.text').textContent + '，' + value);
      }
    }
    const auto = length?.querySelector('input[value="__direction_duration__"]');
    if (auto && duration && auto.defaultChecked && auto.closest('dialog')) {
      auto.closest('label').querySelector('.label').textContent = '跟随方向 · ' + duration;
    }
    const preset = length?.querySelector('.timing-hint');
    if (preset) {
      preset.textContent = length.querySelector('input:checked')?.closest('label').querySelector('.context')?.textContent || '';
    }
    if (tools) {
      const changes = Array.from(tools.querySelectorAll('.changed .text'), item => item.textContent);
      document.getElementById('adjusted').textContent = changes.join('、');
      document.querySelector('.actions .link')?.classList.toggle('edited', !!changes.length || note.value !== note.defaultValue);
    }
    if (!direction || qs.some(q => !q.querySelector('input:checked') && !q.querySelector('textarea').value.trim())) return;
    const name = direction.querySelector('b').textContent;
    document.getElementById('selection').textContent = target ? name + ' · ' + target : name;
  }
  for (const q of qs) {
    const edit = q.querySelector('.write');
    const input = q.querySelector('textarea');
    if (edit) {
      let previous;
      function show(open) {
        input.hidden = !open;
        edit.setAttribute('aria-expanded', String(open));
      }
      function clearChoice() {
        const picked = q.querySelector('input:checked');
        if (!picked) return;
        picked.checked = false;
        update();
      }
      show(!!input.value.trim());
      // The portable collector restores defaults on empty text. While editing,
      // an empty answer still belongs to the author, not the suggested option.
      input.addEventListener('input', clearChoice);
      edit.onclick = () => {
        if (!input.hidden && !input.value.trim()) {
          show(false);
          if (previous) previous.checked = true;
          update();
        } else {
          if (input.hidden) previous = q.querySelector('input:checked');
          clearChoice();
          show(true);
          input.focus();
        }
        refresh();
      };
      q.addEventListener('change', e => {
        if (e.target.type === 'radio') show(false);
      });
    }
    if (!tools?.contains(q)) continue;
    q.querySelector('summary').append(Object.assign(document.createElement('span'), {className:'current'}));
    q.addEventListener('toggle', () => {
      if (!q.open || q.closest('dialog')) return;
      for (const other of tools.querySelectorAll('.q[open]')) if (other !== q) other.open = false;
      document.getElementById('preferences').scrollIntoView({block:'nearest'});
    });
    q.addEventListener('keydown', e => {
      if (e.key === 'Escape' && !e.isComposing && !q.closest('dialog')) {
        q.open = false;
        q.querySelector('summary').focus();
      }
    });
  }
  const note = document.getElementById('creative-note');
  function fit() {
    if (note?.clientWidth) {
      note.style.height = 'auto';
      note.style.height = (note.scrollHeight + 2) + 'px';
    }
  }
  if (note) {
    fit();
    note.addEventListener('focus', fit);
    note.addEventListener('input', fit);
    window.addEventListener('resize', fit);
  }
  // In Studio, keep the canvas for the choice. The same fields and original
  // collector stay alive when the reader closes and reopens a detail sheet.
  if (document.documentElement.classList.contains('embedded') && document.querySelector('.reel')
      && typeof HTMLDialogElement !== 'undefined' && HTMLDialogElement.prototype.showModal) {
    document.documentElement.classList.add('studio');
    const main = document.querySelector('main');
    const card = document.createElement('div');
    card.className = 'composer';
    main.before(card);
    const top = document.createElement('div');
    top.className = 'composer-title';
    const title = document.createElement('h2');
    title.textContent = document.querySelectorAll('.idea').length > 1 ? '选择剪辑方向' : '剪辑方向';
    top.append(title);
    card.append(top, main, document.querySelector('.bar'));
    const bar = document.querySelector('.bar>div');
    const actions = document.createElement('div');
    actions.className = 'actions';
    bar.prepend(actions);
    function sheet(host, label, title, ...nodes) {
      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.className = 'link';
      trigger.textContent = label;
      trigger.setAttribute('aria-haspopup', 'dialog');
      host.append(trigger);
      const panel = document.createElement('dialog');
      panel.setAttribute('aria-label', title);
      const heading = document.createElement('div');
      heading.className = 'sheet-title';
      const caption = document.createElement('h2');
      caption.textContent = title;
      caption.tabIndex = -1;
      caption.autofocus = true;
      const done = document.createElement('button');
      done.type = 'button';
      done.className = 'link';
      done.textContent = '完成';
      done.onclick = () => panel.close();
      heading.append(caption, done);
      panel.append(heading, ...nodes);
      document.body.append(panel);
      function open() {
        panel.showModal();
        panel.scrollTop = 0;
        fit();
      }
      trigger.onclick = open;
      panel.addEventListener('click', e => {
        if (e.target !== panel) return;
        const r = panel.getBoundingClientRect();
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) panel.close();
      });
      panel.addEventListener('close', () => trigger.focus({preventScroll:true}));
      return {open, panel, heading, caption};
    }
    for (const arrangement of document.querySelectorAll('.arrangement')) {
      const name = arrangement.closest('.idea').querySelector('b').textContent;
      sheet(arrangement.closest('.story'), arrangement.querySelector('summary').textContent, name, arrangement.querySelector('.plan'));
      arrangement.remove();
    }
    const prefs = document.getElementById('preferences');
    if (prefs) prefs.open = true;
    const editTitle = prefs ? '调整细节' : '补充想法';
    const editor = sheet(actions, editTitle, editTitle, ...[document.getElementById('note'), prefs].filter(Boolean));
    if (tools) {
      const {panel, heading, caption} = editor;
      for (const edit of tools.querySelectorAll('button.write')) edit.textContent = '自定义…';
      const back = document.createElement('button');
      back.type = 'button';
      back.className = 'back';
      back.setAttribute('aria-label', '返回调整细节');
      heading.prepend(back);
      let scroll = 0;
      function detail(q) {
        scroll = panel.scrollTop;
        q.open = true;
        caption.textContent = q.querySelector('.text').textContent;
        panel.setAttribute('aria-label', caption.textContent);
        panel.classList.add('detail');
        panel.scrollTop = 0;
        caption.focus({preventScroll:true});
      }
      function overview() {
        const current = tools.querySelector('.q[open]');
        if (!current) return;
        current.open = false;
        caption.textContent = editTitle;
        panel.setAttribute('aria-label', editTitle);
        panel.classList.remove('detail');
        if (panel.open) {
          fit();
          panel.scrollTop = scroll;
          current.querySelector('summary').focus({preventScroll:true});
        }
      }
      for (const q of tools.querySelectorAll('.q')) {
        q.querySelector('summary').onclick = e => {
          e.preventDefault();
          detail(q);
        };
      }
      back.onclick = overview;
      panel.addEventListener('cancel', e => {
        if (panel.classList.contains('detail')) { e.preventDefault(); overview(); }
      });
      panel.addEventListener('close', overview);
    }
    const sliders = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    sliders.setAttribute('viewBox','0 0 24 24');
    sliders.setAttribute('aria-hidden', 'true');
    const stroke = document.createElementNS(sliders.namespaceURI, 'path');
    stroke.setAttribute('d', 'M3 7h4m5 0h9M3 17h9m5 0h4M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M17 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0');
    sliders.append(stroke);
    actions.querySelector('button').prepend(sliders);
    const analysis = document.querySelector('.analysis');
    if (analysis) {
      analysis.open = true;
      const {open} = sheet(top, '查看分析', '查看分析', analysis);
      for (const a of document.querySelectorAll('.intro a')) a.addEventListener('click', open);
      const anchor = document.getElementById(location.hash.slice(1));
      if (anchor && analysis.contains(anchor)) open();
    }
    for (const info of document.querySelectorAll('.question-list .reason summary')) {
      const text = info.closest('.q').querySelector('.text');
      info.prepend(text);
      info.setAttribute('aria-label', text.textContent + ' ' + info.title);
    }
    const missing = () => qs.find(q => !q.querySelector('input:checked') && !q.querySelector('textarea').value.trim());
    document.getElementById('save').addEventListener('click', () => {
      const q = missing();
      if (q) {
        q.classList.add('unanswered');
        if (tools?.contains(q)) {
          editor.open();
          q.querySelector('summary').click();
        }
        const input = q.querySelector('textarea:not([hidden])');
        if (input) input.focus();
        else (q.querySelector('.reason summary') || q.querySelector('summary')).focus({preventScroll:true});
      } else if (!document.querySelector('.idea input:checked')) {
        document.querySelector('.idea input')?.focus();
      }
    });
  }
  window.addEventListener('message', e => {
    if (e.source === parent && e.origin === location.origin && e.data?.type === 'va-answers-retry') refresh();
  });
  document.addEventListener('input', refresh);
  document.addEventListener('change', refresh);
  refresh();
});
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _thumb(path: str | None, width: int = 520) -> str:
    if not path or not Path(path).exists():
        return ""
    try:
        from PIL import Image

        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail((width, width))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=72)
        data = base64.b64encode(buf.getvalue()).decode("ascii")
        return f'<img class="thumb" src="data:image/jpeg;base64,{data}" alt="">'
    except Exception:  # noqa: BLE001 - preview is best-effort
        return ""


def _asset_text(value, names: dict[str, str]) -> str:
    """Resolve references in model notes, keeping original names and quoted text intact."""
    return _e(re.sub(r"(?<![a-zA-Z0-9_])a(\d+)(?![a-zA-Z0-9_]|\.[a-zA-Z0-9])",
                     lambda match: names.get(match[0], f"素材 {match[1]}"), str(value or "")))


def _number(value, default=0.0) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return n if math.isfinite(n) and n >= 0 else default


_TOOLS = {
    "purpose": "用途", "platform": "发布平台", "duration_s": "时长", "genre": "类型",
    "thesis": "内容重点", "audience": "目标观众", "tone": "风格", "structure": "内容顺序",
    "visual": "画面", "voiceover": "旁白", "music": "配乐", "must_use": "保留内容", "avoid": "避开内容",
}


def _time_presets(options: list[Option]) -> dict[str, tuple[str, str]]:
    presets = {}
    labels = set()
    for option in options:
        if option.id == DIRECTION_DURATION:
            continue
        match = re.fullmatch(r"((?:约)?\d+(?:\.\d+)?\s*(?:秒|分钟))\s*[：:]\s*(.+)", option.label)
        if not match or option.detail or match[1] in labels:
            return {}
        presets[option.id] = (match[1], match[2])
        labels.add(match[1])
    return presets


def _choices(questions: list[Question], names: dict[str, str] | None = None, dirs: dict | None = None) -> str:
    """Show genuine decisions inline. Other choices are tools the viewer can reach for."""
    if not questions:
        return ""
    names = names or {}
    required, tools = [], []
    for index, q in enumerate(questions, start=1):
        defaults = [o for o in q.options if o.id == q.default]
        optional = (q.allow_delegate and q.status == "open" and q.default.strip()
                    and len(defaults) == 1 and defaults[0].label.strip())
        field = q.subject.removeprefix("brief.")
        text = _asset_text(q.text, names)
        title = _TOOLS.get(field) if optional else None
        attrs = " name='adjust'" if optional else " open"
        parts = [
            f"<details class='q' data-id='{_e(q.id)}' data-field='{_e(field)}'{attrs}>"
            f"<summary><span class='text'>{title or text}</span><span class='value'></span></summary>"
            f"<div class='choices' role='group' aria-label='{text}'>"
        ]
        if title and text and q.asked_by not in ("intent(confirm)", "intent(disagreement)"):
            parts.append(f"<p class='prompt'>{text}</p>")
        if q.why and q.why.strip() != "已选好建议做法，需要时可以调整。":
            info = ("<summary>为什么这样建议</summary>" if optional else
                    "<summary aria-label='为什么需要确认' title='为什么需要确认'>"
                    "<svg viewBox='0 0 24 24' aria-hidden='true'><circle cx='12' cy='12' r='9'/>"
                    "<path d='M11 11h1v5m-1 0h2m-1-9v.2'/></svg></summary>")
            parts.append(f"<details class='reason'>{info}<p>{_asset_text(q.why, names)}</p></details>")
        default, options = q.default, q.options
        if dirs and follow_duration(q, dirs):
            default = DIRECTION_DURATION
            options = [Option(id=default, label="按所选方向的时长"), *options]
        # Old generated durations often include a sentence about what fits.
        # Keep the exact option ids, and show the selected description only.
        timings = _time_presets(options) if optional and field == "duration_s" else {}
        compact = bool(timings) or all(not o.detail and len(o.label) <= 17 for o in options)
        parts.append("<div class='replies" + (" compact" if compact else "") + "'>")
        for opt in options:
            checked = " checked" if optional and opt.id == default else ""
            label, context = timings.get(opt.id, (opt.label, ""))
            hint = f" title='{_asset_text(opt.label, names)}'" if context else ""
            detail = f"<span class='mute small'>{_asset_text(opt.detail, names)}</span>" if opt.detail else ""
            if optional and field != "duration_s" and not opt.detail and "：" in label:
                head, _, rest = label.partition("：")
                if head and rest and len(head) <= 16:
                    label = head
                    detail = f"<span class='mute small'>{_asset_text(rest, names)}</span>"
            if context:
                detail = f"<span class='context'>{_asset_text(context, names)}</span>"
            parts.append(
                f"<label class='opt option'{hint}><input type='radio' name='{_e(q.id)}' value='{_e(opt.id)}'{checked}>"
                f"<span><span class='label'>{_asset_text(label, names)}</span>{detail}</span></label>"
            )
        if options:
            parts.append(f"<button type='button' class='write' aria-controls='reply-{index}' "
                         "aria-expanded='false'>自己写</button>")
        parts.append("</div>")
        if timings:
            parts.append("<p class='timing-hint' aria-live='polite'></p>")
        parts.append(f"<textarea id='reply-{index}' rows='1' aria-label='{text} 自己写' "
                     "placeholder='写下你的想法'></textarea>")
        parts.append("</div></details>")
        (tools if optional else required).extend(parts)
    parts = ["<section id='q'>"]
    if required:
        parts.append("<div class='surface question-list'>")
        parts.extend(required)
        parts.append("</div>")
    if tools:
        parts.append("<details id='preferences' class='surface'><summary>调整细节"
                     "<span id='adjusted'></span></summary><div class='tools'>")
        parts.extend(tools)
        parts.append("</div></details>")
    return "".join(parts) + "</section>"


def _duration(value) -> str:
    seconds = _number(value)
    if not seconds:
        return ""
    minutes, rest = divmod(seconds, 60)
    if not rest:
        return f"{minutes:g} 分钟"
    return (f"{minutes:g} 分 " if minutes else "") + f"{rest:g} 秒"


def _directions(dirs: dict, names: dict[str, str]) -> str:
    items = [d for d in dirs.get("directions") or [] if isinstance(d, dict)]
    if not items:
        return ""
    parts = ["<section id='g1'>"
             f"<div class='reel' role='group' aria-label='剪辑方向' style='--count:{len(items)}'>"]
    a = parts.append

    def note(text) -> str:
        return _asset_text(text, names)

    for index, d in enumerate(items, 1):
        suggested = d.get("id") == dirs.get("recommended")
        checked = " checked" if suggested else ""
        rec = "<span class='tag'>推荐</span>" if suggested and len(items) > 1 else ""
        a(f"<div class='idea'><label class='opt' style='grid-column:{index}'><input type='radio' name='direction' "
          f"value='{_e(d.get('id'))}'{checked}><b>{note(d.get('name')) or f'方向 {index}'}</b>")
        duration = _duration(d.get("duration_s"))
        if duration or rec:
            a(f"<span class='timing'>{rec}<span class='duration' data-original='{duration}'>{duration}</span></span>")
        a("</label><div class='story' aria-live='polite'>")

        vo = d.get("voiceover")
        music = d.get("music")
        line = vo.get("sample_line") if isinstance(vo, dict) and vo.get("enabled", True) else None
        hook = d.get("hook")
        # Let a single line carry the first impression. Keep the full wording
        # and production outline together for people who want to read further.
        logline = d.get("logline")
        opener = str(line or hook or logline or "").strip()
        first = re.match(r"^(.{7,}?[。！？!?])(?=[^」』”’])", opener) if len(opener) > 26 else None
        if opener:
            excerpt = first[1] if first else opener
            lead = f"「{_e(excerpt)}」" if line else note(excerpt)
            a(f"<p class='lead'>{lead}</p>")

        details = []
        if logline and logline not in (line, hook) and (hook or line or first):
            details.append(f"<p class='summary'>{note(logline)}</p>")
        if hook and hook != line and (line or first):
            details.append(f"<div class='opening'><b>开场</b><p>{note(hook)}</p></div>")
        if line and first and str(line) not in str(hook or ""):
            details.append(f"<div class='opening'><b>开场旁白</b><p>「{_e(line)}」</p></div>")
        beats = []
        for b in d.get("structure") or []:
            if not isinstance(b, dict):
                continue
            beats.append(f"<li><div><b>{note(b.get('beat'))}</b>"
                         f"<span class='duration'>{_duration(b.get('dur_s'))}</span></div>"
                         f"<p>{note(b.get('content'))}</p></li>")
        if beats:
            details.append("<ol class='sequence'>" + "".join(beats) + "</ol>")

        sound = []
        if isinstance(vo, dict):
            if not vo.get("enabled", True):
                sound.append("<dt>旁白</dt><dd>无旁白</dd>")
            elif vo.get("voice"):
                sound.append(f"<dt>旁白</dt><dd>{note(vo['voice'])}</dd>")
        if isinstance(music, dict):
            mood = music.get("mood") if music.get("enabled", True) else "无配乐"
            if mood:
                sound.append(f"<dt>配乐</dt><dd>{note(mood)}</dd>")
        if sound:
            details.append("<dl class='sound'>" + "".join(sound) + "</dl>")
        if details:
            a("<details class='arrangement'><summary>剧本安排</summary><div class='plan'>")
            a("".join(details))
            a("</div></details>")
        a("</div></div>")
    return "".join(parts) + "</div></section>"


def _analysis(brief: Brief, und: dict, names: dict[str, str], *, creative: bool = False) -> str:
    """A short editorial reading, kept separate from the user's actual instructions."""
    rows = []
    for label, value in (
        ("想讲什么", brief.get("thesis") or (brief.get("creative_note") if creative else und.get("topic"))),
        ("给谁看", brief.get("audience")),
        ("整体风格", brief.get("tone")),
    ):
        if not isinstance(value, str) or value.strip() in {"", "待定", "待确定", "未确定", "待确认"}:
            continue
        if creative and ("创意需求.md" in value or clean_note(value) != value):
            continue
        rows.append(f"<div><dt>{label}</dt><dd>{_asset_text(value, names)}</dd></div>")
    if not rows:
        return "<p>可以先选一个方向，再补充想讲的内容。</p>" if creative else ""
    return "<dl class='reading'>" + "".join(rows) + "</dl>"


def _facts(facts: list[dict] | None) -> str:
    if not facts:
        return ""
    rows = []
    for fact in facts:
        reason = f"<p class='mute'>{_e(fact['why'])}</p>" if fact.get("why") else ""
        rows.append(f"<li>{_e(fact.get('about'))}{reason}</li>")
    return (f"<details id='facts'><summary>需要核实的内容 <span class='small warn'>{len(facts)} 处</span></summary>"
            "<ul>" + "".join(rows) + "</ul></details>")


def _assets(cards: list[AssetCard]) -> str:
    if not cards:
        return ""
    parts = [f"<details id='assets'><summary>已导入的素材 <span class='small mute'>{len(cards)} 份</span></summary>"
             "<div><div class='grid'>"]
    for c in cards:
        parts.append(f"<div class='card'>{_thumb(c.preview)}<h3>{_e(c.name)}</h3>")
        if c.error:
            parts.append("<p class='warn small'>未能读取，请检查原文件。</p>")
        elif line := (c.summary or {}).get("one_line"):
            parts.append(f"<p>{_e(line)}</p>")
        if c.transcript:
            parts.append("<details><summary>查看对白</summary>")
            for segment in c.transcript[:40]:
                seconds = int(_number(segment.get("start")))
                parts.append(f"<p><time>{seconds//60:02d}:{seconds%60:02d}</time> {_e(segment.get('text'))}</p>")
            parts.append("</details>")
        parts.append("</div>")
    return "".join(parts) + "</div></div></details>"


def _report_details(overview: str, facts: str = "", media: str = "") -> str:
    if not (overview or facts or media):
        return ""
    # Old links to #assets should still open the reading for story-only projects.
    outer, inner = ("references", "analysis") if media else ("assets", "references")
    return (f"<details id='{outer}' class='analysis'><summary>查看分析</summary>"
            f"<div id='{inner}'>{overview}{facts}{media}</div></details>")


def _note(value) -> str:
    return ("<div id='note'><label for='creative-note'>我的想法</label>"
            "<textarea id='creative-note' rows='1' maxlength='24000' "
            "placeholder='还想怎么改？比如，开头节奏快一点'>"
            f"{_e(value)}</textarea></div>")


def write_report(out: Path, folder: Path, cards: list[AssetCard], und: dict, brief: Brief,
                 questions: list[Question], dirs: dict, facts: list[dict] | None = None) -> Path:
    legacy = len(cards) == 1 and is_creative(out.parent, cards[0].path)
    creative = folder == out.parent / "creative" and (legacy or not cards)
    if creative:
        cards = []
    names = {c.id: c.name for c in cards}
    note = brief.get("creative_note")
    if creative and legacy:
        note = clean_note(note)

    parts: list[str] = []
    a = parts.append
    script = JS + ENHANCE_JS
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    a("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
      '<meta name="opendeo-report" content="3">'
      "<meta name='viewport' content='width=device-width,initial-scale=1'>"
      '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; base-uri \'none\'; '
      f"form-action 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'sha256-{digest}'\">"
      f"<title>openDEO · 确认方向</title><style>{CSS}</style></head><body>"
      "<header><div><b>openDEO</b><span>确认方向</span></div></header><main>")
    topic = "选择剪辑方向" if creative else _asset_text(und.get("topic") or "这条片子怎么剪？", names)
    a("<div class='intro'>")
    preview = next((c.preview for c in cards if c.preview and c.kind in {"image", "video"}), None)
    if cover := _thumb(preview, width=280):
        a(f"<a href='#assets' class='cover' aria-label='查看素材'>{cover}</a>")
    a(f"<div><h1 title='{topic}'>{topic}</h1><div class='meta'>")
    if cards:
        a(f"<a href='#assets'>{len(cards)} 份素材</a>")
    if facts:
        a(f"<a class='warn' href='#facts'>有 {len(facts)} 处需要核实</a>")
    a("</div></div></div>")
    a(_directions(dirs, names))
    a(_choices(questions, names, dirs))
    a("<div class='surface library'>")
    a(_note(note))
    a(_report_details(_analysis(brief, und, names, creative=creative), _facts(facts), _assets(cards)))
    a("<details id='answer-details'><summary>查看回答文件内容</summary><div>"
      "<pre id='answers' class='small mute'>导出后可在这里查看回答。发给剪辑师，或用 va answer 导入 answers.json。</pre>"
      "</div></details></div></main>")
    a("<footer class='bar'><div><span id='selection' role='status'></span>"
      "<button id='save'><svg class='download' viewBox='0 0 24 24' aria-hidden='true'>"
      "<path d='M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4'/></svg>"
      "<span id='submit-label' style='color:white;font-size:inherit'>导出回答</span></button></div></footer>")
    a(f"<script>{script}</script></body></html>")
    out.write_text("".join(parts), encoding="utf-8")
    return out
