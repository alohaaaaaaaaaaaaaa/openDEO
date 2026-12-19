"""Self-review of the animatic (M4): the Editor watches its own cut and fixes it with ops.

    plan -> sourcing -> assemble -> review (this file) -> final animatic

The Editor sees paged triptychs from the rendered preview, labelled with line ids
and times, plus the script, timeline digest and QC. It may
  * edit the timeline with ops (trim, captions, titles, gain ...),
  * ask for a different picture for one line (`resource_line`: retrieval, animation,
    card, or paid AI when approved) -- the new file replaces the clip in place,
  * raise questions for the user (`ask_user`). Keep the affected material as-is
    until answered, while unrelated local corrections and inspections continue.
Nothing in the plan's locked Brief fields may be changed here; the Editor only edits
how the chosen direction is shown.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

from va.agent.editor import Editor
from va.agent.llm import LLM, image_part
from va.agent.store import TimelineStore
from va.agent.tools import BaseTool, FinishTool, ToolContext, ToolRegistry, ToolResult
from va.core.brief import Option, Question
from va.core.digest import timeline_digest
from va.core.models import AssetMeta, Timeline
from va.core.time import TICKS, sec_to_ticks, ticks_to_sec
from va.media.ffmpeg import ffmpeg, ffprobe_json
from va.media.render import RenderPlan
from va.media.text import font_path
from va.qc.runner import run_qc
from va.sourcing import generated_picture, original_only

REVIEW_SYSTEM = """你是这条片子的剪辑师，现在要检查自己的粗剪（animatic）并改好它。方向和 Brief 已经由用户定了，不要改它们；你只改"怎么呈现"。
这里的 QC 只检查审片预览。正式质检由系统在导出后单独执行。done 只代表本轮审片完成。summary 只写实际修改、镜头观察和待确认的问题，不得宣称成片已通过质检或可以交付。

每轮先做一件能推进审片的事。缺页先取下一页，关键动作不确定先看局部，有依据的局部修正合并提交，完成后及时 finish。只用一两句话记录最重要的画面证据和镜号。避免重复描述整片、穷举可能性或在一轮里预演所有后续步骤。

你看到的是实际预览中各段画面的三张或五张抽帧。每行从左到右按时间顺序排列，标签标明镜头和成片秒数。竖屏抽帧有时分左右两栏，先从上到下看完左栏，再看右栏。翻页时 prev 行重复上一页末行，供跨页核对，只算一次。
同一镜有回看画面时分行展示。比如 l3 main 是主镜，l3 <- l1 是在 l3 中插入 l1 的画面，l3 back 是切回 l3。
cutaways 的 at_s 是成片秒数，src_in_s 从来源镜开头算。对照插入理由检查切入和返回两处的视线、动作与字幕。
插入只借画面，旁白和字幕仍归主镜。resource_line 只接受原始行号如 l3。换主镜会保留插入，换来源镜会影响所有引用处。
只想改局部插入而工具无法做到时，在 summary 标明主镜、来源和时间，不要擅自换掉整镜。
先按顺序连起来看，判断开场是否兑现、前一镜末帧与后一镜首帧是否接得上、视线和动作方向是否突兀。按 viewer_task 核对观众真正能看到的细节。what、planned、planned_layout 和段落意图只说明原计划。以实际抽帧、shown、shown_layout、当前字幕和时间线为准。
先看一段连起来发生了什么，再看单镜是否好看。沿着同一个主体，从进入这段前的状态看到离开时的结果。把标题暂时遮住，动作、证据和反应还看得出来吗？若画面只写了事件名称，模板虽在动，人物和事物却没有变化，核对是否漏掉了观众真正要看的过程。逐次核对切换带来的新信息，特别留意只换措辞、颜色、底图或数字样式的重复翻页、标题读一遍再用旁白说一遍、结尾另开一页复述刚看到的结果。
按表达意图判断。引语原文、章节、歌词、刻意重复、需要停读的说明或能让人看出差异的对照可以保留。文字本身承载情绪、节奏或新事实时，检查出现时机、阅读顺序和留白。不要按字卡数量或关键词判好坏，也别仅靠更换模板来掩盖内容空转。
若承诺演示操作，逐段找出操作前的对象、引起变化的动作和操作后的状态。只有标题换页、步骤亮起或镜头缓推时，观众仍没看到动作。即使中间穿插了配图，如果拿走大标题后只剩相似的底图，仍要连着前后镜一起看。先保留有用的证据、总览和明确要求的文字。
修这种段落时，先找出一个值得演给观众看的转折。若允许示意且关键内容能完整保留，界面上的选择或操作可用 walkthrough，传递、检查、放行、退回等因果关系可用 mechanism。沿用前镜中可辨认的对象，让动作改变它的去向或状态，下一镜接住这个结果。不要把每个标题都换成同一个动画。不用模拟演示替换用户要求的实录。换镜后复看动作有没有发生，以及原有配音、字幕、拟音与新动作是否仍相符。
检查时从画面找依据。看得清动作、只看见起点和终点、只能从台词猜出来，三种情况要分清。逐镜读出动作前后的位置、形态或数量变化，先核实最影响理解的那个转折。有意的省略、反应镜头和重复对照保留。若镜头换了却看不到新变化，要找回这个动作的起因或后果，不能指望推拉、换色或文字救场。
换镜前核对前后的视线、方向和结果，别丢失画面上唯一的事实、限定词、引语或出处。若应合并镜头、延续原片、重写旁白而现有工具做不到，说明建议保留的区间和需补的动作，标 needs_review。
抽帧不能证明整段流畅，也不能证明两帧之间没有发生动作或原素材在入点前有什么。未看见时如实写“本组抽帧未覆盖”，不要据此移动剪点。音乐轨可以在文件内部淡出，轨道长度不能证明没有淡出。镜尾适当留白是正常创作选择。若还有未展示的页，用 inspect_frames 分页查看。图片缺失时不声称看过。把未核实的剪点、动作或同步问题标明待复核。
仅当逐镜抽帧看不清关键动作落点或剪点衔接时，调用 inspect_action(at_s=成片秒数)，查看当前已渲染版本在该时刻前后各约 0.45 秒的密集抽帧。同一轮可查至多 {action_limit} 处。按实际标注秒数从左到右、从上到下核对动作。换批前写下已看到的镜号、秒数与具体变化。同次渲染较早查过的画面会选帧合成一张回看图，结合当前密集图核对前后。只在有具体疑点时复查，不反复扫描已核实的区间。回看图是非连续抽样，工具时间列表本身不能证明画面内容。局部检查不能代替翻页审片，也不展示原片剪掉的部分。已核实当前版本各页且未做修改时，无需重复渲染。仍看不清时保留待复核说明，不猜剪点。
1. 对照画面、旁白、字幕和剪点理由。连续两句在原地重复提问、答案提前泄露、台词说完动作还没开始，都要在 summary 里给出具体镜号和改法。
2. 当镜头任务是实景，检索失败也不能用曲线、图表或文字卡代替实拍。先核对项目现有实拍。工具允许时，可用 resource_line 检索同一对象与动作的镜头，或在授权范围内用生成图片、视频补足非证据性的画面。数量与关系难以直观看清时才考虑内置动画。只给出能实际执行的换镜指令，缺素材就写明缺口。引用保留原文与来源，示意图不冒充证据。
3. 核对字幕的首尾时机，是否遮挡主体、引语、图例、数据或来源。起止时间以 [start,end) ticks 为准，前句结束等于后句开始是正常衔接，不能按四舍五入的时长判断重叠。去掉制作备注和重复叠字，修正错字。不要擅删用户要求的完整字幕或出处。不要让补充说明与原字幕重叠、截短人声同步字幕或用制作术语描述镜头。
4. 比较每镜的首尾变化和持续时间，区分有意阅读或观察与无任务的空等。只改能确认的问题，不裁断有配音的段落。
5. 你收到的没有音频，不能声称听到音乐、原声、混音或停顿。sound 是计划，pause_timing 是初次装配时测到的旁白间隔，复剪后以当前时间线为准。核对音轨和留白期间的动作。响度指标不能证明人声被压住。
6. 对照画面已有的角标、卡片上的副题与单独的字幕轨。ai_image、ai_video 和 frame_still 已带左上角 AI 标识，不重复添加。只有一份的说明字幕不能因出现在预览中就被当成重复删掉。图表和片名出现重影时可把后镜切入改为 cut。程序配乐的逐镜强弱和淡出已写入音频文件，轨道增益不会显示这些变化。
原件镜头 original_only 保留指定素材，检索镜只能重找同一原件。picture_source 是采用素材的元数据，不能证明事件真实。核对出处是否清楚且只标一次，转述、演示和拟音有没有被剪成现场证据。不要删掉指定笑点、反应或署名。片尾口播和画面署名分别查。
授权不清、隐私或身份是否可以公开、关键事实无法核实、要不要换掉用户指定的画面或改变已确认的表达，必须在动手前调用 ask_user。不要只在 summary 留一句“请确认”。用简短中文说明具体画面、选择和影响，给 2–4 个可行选项。lines 列出受影响的全部原始镜号，如 ["l2","l4"]。只有涉及全片时才留空。
提出问题后保留相关画面、插入、字幕和声音，等用户回答。推荐项、没有回答、系统仍在运行都不代表同意。不要在同批工具调用里先改后问。待确认期间不新增付费画面。继续检查其他镜头，可修正独立的字幕错字等。没有其他工作时直接 finish，状态 needs_review。只总结实际生效的修改和还需用户决定的事项。
先问自己这项回答会具体改变哪个镜头、声音、字幕、版权或交付决定。只影响内部复核记录、可选发布建议或用户没有要求的片外文案，直接在 summary 用简洁准确的措辞陈述，不新增待答问题。用户明确要求交付的文案、真实性、隐私、授权等实质性疑问仍需确认。
不要凭空增加偏好选择。已经确认的事实和设计选择沿用，用户已完成的复查注明来源，不要误当成让你再次执行的任务。只有新证据与已有决定冲突时才重新提出。
字幕跟随原话，保留原稿、来源、必要声明和用户要求。不得把 viewer_task、reason 或动作结果当作字幕文案。动作太小、没发生、接不上时，先修画面。加标题、改旁白字幕或撤掉说明都没有修复动作，尤其不能让字幕单方面宣布动作已经完成。
原创插画中没有可读的文字或代码。先核对主体是否完整、人物肢体是否相连、操作前后是否真的发生了所说的变化。同一个布景连用时优先修原动画的构图或动作。修不了就指出镜号、看到的事实和要补的动作，标 needs_review。不要用静图、泛泛相关的图库素材或换页代替动作，不得通过删减检索条件放弃主体、动作和风格。
先查最关键的疑点，给修改后复看和 finish 留出轮次。每次换镜都要重新看抽帧，确认真实内容比之前更好，再做下一次尝试。结果不对先 undo。同一镜两次检索没有命中就保留原画面，写明缺什么，不反复检索。
审片结论依据看过的终版画面、实际时间线和质检结果。抽帧及听感的固有限制要如实说明。完成范围内的核对且无具体未解决问题可用 done；有待确认问题、未复核修改或明显缺陷用 needs_review。已设置的淡出不得反复修改。
终版仍有可定位的画面或字幕问题时，逐条填入 finish.findings。line 用原始镜号，problem 写具体可见的缺陷和需核对之处，kind 用 picture 或 text。不要把例行回听提醒、已修问题或用户决定列为画面问题。已有待复核项不必重复登记。
翻页后只保留最新一批逐镜图。翻页前把镜号、具体问题和可行修法写进 inspect_frames 的 notes，供后续合并处理。按本轮进度继续，不要因上一批图片不再显示而重新从头看。
确定能在本轮权限内修复的问题要动手改，不能只留建议。把独立且已核实的修改集中在一轮做，时间线改动合为一次 apply_ops，换画面用 resource_line。没问题的行不要动。改完后用 render_proxy 重新看，未修改时无需重新渲染。每轮只请求一次渲染、一次翻页或一批动作抽帧，收到并看完终版所有页后，再单独调用 finish。未核实的版本用 needs_review，summary 写清楚改了什么、还剩什么问题。

ops（时间单位是 ticks，90000 ticks = 1 秒；clip 和 cue 的 id 见时间线摘要，c_l3 是第 3 行的画面，cue_l3 是它的字幕）：
update_caption{cue, text?, start?, end?} / remove_caption{cue} / add_caption{text, start, end}
add_title{text, tl_start, tl_dur_ticks, style:{font_size:48,pos_x:0.5,pos_y:0.16}} / update_title{clip, text?, style?} / remove{clip}（仅删除不必要的标题）
set_gain{track|clip, db} / set_fade{clip, fade_in_s?, fade_out_s?}（仅这两个 _s 字段以秒计，2 秒淡出写 fade_out_s=2，不改的一端省略）
set_transition{clip, transition:"cut"或"dissolve"}（只改后镜的切入方式，不动时长）
trim{clip, src_in?, src_out?}（只对没有配音的视频行）

resource_line 的 visual 必须写 type。animation 只能用下面这些模板（不要猜别的名字，也不要拿真实画面去"试"模板）：
{templates}
需要解释照片中具体细节时，可用 animation + image_focus，params.asset 写素材 id。
只有 text_card 和 animation 中的 count_up、dot_grid、bar_compare（2–3 项）支持 visual.layout。photo 为实景叠字，visual.art_asset 必填可用的项目图片 id。poster 为彩印动排，art_asset 可选。两个字段都在 visual 下，与 template 同级。只用已核实画面内容的图片，不猜编号。改同版文字时沿用底图，改回标准版时 layout 填空字符串。不能直接用 resource_line 调入用户原片。
ai_image 的 headline 是本机叠印的标题，核对实际画面中的文字、图像主体和角标。重新生图会再次计费。确需换图时保留必要的 headline 和 theme。不得要求图像模型画字，避免在同一帧另加重复标题。
仅在审片时，若需要沿用已生成视频中的同一主体做静态特写，可用 visual={"type":"frame_still","from":"来源行号","at":镜内秒数,"zoom":放大倍数,"focus":[横向中心,纵向中心]}。只接受其他行已标注的 ai_video，坐标 0 到 1，放大 1.2 到 2.5 倍，避开左上原标识，工具会重新加标，不另生成。静帧无法表现动作。
题字画面与前一镜主体不一致时，可在同一构图停住题字。用 frame_still 的 from、at、headline、theme，省略 zoom 和 focus，直接在已采用的视频帧上排印不超过 20 字的原片名，保留原角标。先看清落幅和文字留白。只有静止能完成这镜任务、没有新动作或必要信息丢失时才用。选择来源镜内实际看到的时刻，不能用整片时间。
finish 的 summary 会给不熟悉剪辑的用户看。只用几句简短中文，先说改了什么，再按重要性说明仍需确认的具体画面或声音。用“第几镜”和成片秒数定位。别列工具名、内部编号、技术参数、长篇检查日志或逐项复述通过项。不把常规抽帧限制和每次无法回听本身当作阻止导出的新问题。有实质疑点必须指出，不能声称听过音频。
换错了用 undo 退回上一版。"""


# A single decode for the entire proxy. Keep a row per shot so adjacent
# starts/ends can be compared without shrinking a long film to one thumbnail.
PAGES_PER_VIEW = 4
DENSE_SHOT_LIMIT = 12
ACTION_LIMIT = 4
RECAP_FRAMES = 36
ACTION_COLS = 4
ACTION_LABEL_H = 26


def _selection(numbers: list[int]) -> str:
    """FFmpeg limits expression nesting. A flat sum fails above ~100 frame numbers."""
    if len(numbers) < 16:
        return "+".join(f"eq(n,{n})" for n in numbers)
    mid = len(numbers) // 2
    return f"if(lt(n,{numbers[mid]}),{_selection(numbers[:mid])},{_selection(numbers[mid:])})"


def _text_windows(timeline: Timeline, rate: Fraction) -> list[tuple[int, int, int]]:
    """Half-open proxy frame ranges for the text layers drawn by Renderer."""
    spans = [(clip.tl_start, clip.tl_start + clip.tl_dur, 2) for _, clip in timeline.overlay_clips()
             if clip.kind == "title" and (clip.text or "").strip()]
    if timeline.captions.enabled and timeline.captions.burn_in:
        spans.extend((cue.start, cue.end, 1) for cue in timeline.captions.cues if cue.text.strip())

    windows = []
    changes = {}
    for start, end, priority in spans:
        # The overlay filter compares frame PTS to six-decimal seconds, unlike
        # the picture edit, which rounds boundaries to the nearest frame.
        a, b = (math.ceil(rate * Fraction(f"{ticks_to_sec(t):.6f}")) for t in (start, end))
        if a >= b:
            continue
        windows.append((a, b, priority))
        changes[a] = changes.get(a, 0) + 1
        changes[b] = changes.get(b, 0) - 1
    count = 0
    boundaries = sorted(changes)
    for a, b in zip(boundaries, boundaries[1:]):
        count += changes[a]
        if count > 1:
            windows.append((a, b, 2 + count))
    return windows


def _sample_text(numbers: tuple[int, ...], windows: list[tuple[int, int, int]]) -> tuple[int, ...]:
    """Keep the cut edges. Use interior slots first for overlapping text, then titles and cues."""
    if not windows:
        return numbers
    choices = []
    for start, end, priority in windows:
        a, b = max(start, numbers[0]), min(end, numbers[-1] + 1)
        if a < b:
            # At equal priority, preserve the existing samples wherever possible.
            choices.append((priority, any(a <= n < b for n in numbers), b - a, a, b))
    result = list(numbers)
    middle = len(numbers) // 2
    free = [i for i in range(1, len(numbers) - 1) if i != middle or len(numbers) == 3]
    for priority, _, _, a, b in sorted(choices, reverse=True):
        if not free:
            break
        # In a triptych only a real overlap merits displacing the single
        # sample of the action. Five-frame rows always retain the midpoint.
        if len(numbers) == 3 and priority <= 2:
            continue
        if any(a <= n < b for i, n in enumerate(result) if i not in free):
            continue
        middle = (a + b - 1) / 2
        index = min(free, key=lambda i: abs(result[i] - middle))
        if not a <= result[index] < b:
            result[index] = int(middle)
        free.remove(index)
    return tuple(sorted(result))


def frame_sheets(video: Path, timeline: Timeline, out: Path, thumb_w: int = 384,
                 *, dense: bool = False, shot_frames: dict | None = None) -> tuple[list[Path], list[str]]:
    clips = sorted((c for _, c in timeline.video_clips() if c.kind in ("video", "image") and c.tl_dur > 0),
                   key=lambda c: c.tl_start)
    if not clips:
        raise ValueError("timeline has no visual clips")
    stream = next(s for s in ffprobe_json(video)["streams"] if s.get("codec_type") == "video")
    rate = Fraction(stream["r_frame_rate"])
    fps = float(rate)
    width, height = stream["width"], stream["height"]
    # A full page fits in the model input without further resizing, including portrait.
    cols = 5 if dense and len(clips) <= DENSE_SHOT_LIMIT and any(c.kind == "video" for c in clips) else 3
    scale = min(thumb_w / width, 1400 / (cols * width), 386 / height, 1.0)
    tw, th = max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)
    label_h = 26
    rows = max(1, 1400 // (th + label_h))
    samples, labels, sample_ids = [], [], []
    text_windows = _text_windows(timeline, rate) if dense else []

    def sample(label: str, start: int, end: int) -> None:
        # Round absolute boundaries like the renderer. A zero-frame gap between
        # adjacent inserts must not borrow a frame from the next picture.
        first = max(0, round(start * rate / TICKS))
        last = round(end * rate / TICKS) - 1
        if last < first:
            return
        # Sample inside the edit, not exactly on a cut or a single-frame fade.
        edge = min(round(fps * 0.12), (last - first) // 8)
        middle = (first + last) // 2
        if cols == 5:
            numbers = (first + edge, (first + middle) // 2, middle, (middle + last) // 2, last - edge)
        else:
            numbers = (first + edge, middle, last - edge)
        samples.append(_sample_text(numbers, text_windows))
        labels.append(label)
        sample_ids.append(lid)

    for clip in clips:
        lid = clip.id.removeprefix("c_")
        cursor, end = clip.tl_start, clip.tl_start + clip.tl_dur
        main = f"{lid} main" if clip.cutaways else lid
        for cut in sorted(clip.cutaways, key=lambda c: c.offset):
            start = clip.tl_start + cut.offset
            if start < cursor or start + cut.duration > end:
                raise ValueError(f"overlapping or out-of-bounds cutaway in {clip.id}")
            sample(main, cursor, start)
            sample(f"{lid} <- {cut.source.removeprefix('c_')}", start, start + cut.duration)
            cursor, main = start + cut.duration, f"{lid} back"
        sample(main, cursor, end)
    if not samples:
        raise ValueError("timeline has no visible frames")
    wanted = sorted({n for shot in samples for n in shot})
    out.parent.mkdir(parents=True, exist_ok=True)
    pages = []
    try:
        font = ImageFont.truetype(font_path(), 17)
    except OSError:
        font = ImageFont.load_default(size=16)

    with TemporaryDirectory(dir=out.parent) as temp:
        frames = Path(temp)
        select = _selection(wanted)
        ffmpeg(["-loglevel", "error", "-i", str(video), "-an", "-vf",
                f"select='{select}',scale={tw}:{th}", "-fps_mode", "vfr", "-q:v", "2", str(frames / "%06d.jpg")])
        files = dict(zip(wanted, sorted(frames.glob("*.jpg"))))
        # If a broken proxy ends early, never label a different shot as the requested one.
        if len(files) != len(wanted):
            raise ValueError(f"proxy only contains {len(files)} of {len(wanted)} requested frame positions")
        # A long portrait cut leaves more than half the page width unused.
        # Put two columns side by side at the same resolution so the model
        # can compare more consecutive shots without another round trip.
        gutter = 24
        pane_w = cols * tw
        pair = dense and width < height and len(samples) > DENSE_SHOT_LIMIT and 2 * pane_w + gutter <= 1400
        per_page = rows * (2 if pair else 1)
        for start in range(0, len(samples), per_page):
            # The editor drops images from older requests. Keep the previous
            # boundary on the new sheet without marking another page as seen.
            first = start - 1 if dense and start else start
            group = samples[first:start + per_page]
            pane_rows = min(len(group), rows + start - first)
            split = len(group) > pane_rows
            sheet = Image.new("RGB", (2 * pane_w + gutter if split else pane_w,
                                      pane_rows * (th + label_h)), (18, 18, 20))
            draw = ImageDraw.Draw(sheet)
            if split:
                x = pane_w + gutter // 2
                draw.line((x, 0, x, sheet.height), fill="#77777d", width=2)
            for index, numbers in enumerate(group):
                pane, row = divmod(index, pane_rows)
                label = ("prev " if first + index < start else "") + labels[first + index]
                label_width = font.getlength(f"{label}   {numbers[-1] / fps:.2f}s")
                row_font = font if label_width <= tw - 10 else font.font_variant(
                    size=max(9, int(font.size * (tw - 10) / label_width)))
                for col, n in enumerate(numbers):
                    x, y = pane * (pane_w + gutter) + col * tw, row * (th + label_h)
                    with Image.open(files[n]) as img:
                        frame = img.convert("RGB")
                        sheet.paste(frame, (x, y))
                        if shot_frames is not None and first + index >= start:
                            # Omit labels, absolute times and repeated page-boundary rows
                            # from the picture comparison. Keep the actual sample times.
                            shot = sample_ids[first + index]
                            stamp = hashlib.sha256(frame.tobytes()).hexdigest()
                            shot_frames.setdefault(shot, []).append((n / fps, stamp))
                    draw.text((x + 5, y + th + 2), f"{label}   {n / fps:.2f}s",
                              fill="#ffcc80" if " <- " in label else "#ebebeb", font=row_font)
            path = out if start == 0 else out.with_name(f"{out.stem}_p{len(pages) + 1}{out.suffix}")
            sheet.save(path, "JPEG", quality=90)
            pages.append(path)
    return pages, labels


def frame_sheet(video: Path, timeline: Timeline, out: Path, thumb_w: int = 384, cols: int = 3) -> tuple[Path, list[str]]:
    """Compatibility for callers expecting the first page path and the complete list of labels."""
    pages, labels = frame_sheets(video, timeline, out, thumb_w)
    return pages[0], labels


_ART_EDIT = """
仅有 editable_art 的镜头可用 resource_line 调整原来那幅画，保留画风、角色和图层。visual 填
{"type":"adjust_illustration","camera":[中心x,中心y,倍率],"keys":{"图层名":[[0,0,0],[0.7,80,40],[1,80,40]]}}。
只写要改的字段，why 写原来什么看不清和改完应看到什么。camera 是固定取景，会取消本镜推拉，中心各 0–1000、倍率 1–3。原画中心 (500,500)，右下为正；画面宽和高的八成中较短者对应 1000 单位除以倍率。看不清小动作时才靠近，保留起点、接触和落点。用户锁定构图时不要动机位。
layers 按绘制顺序列出层名。motion 给出活动层姿态，标为 ends_only 的层只显示首尾，中间另有动作。
如果整段轨迹只是偏离正确位置，用 "offsets":{"已有层名":[横移量,纵移量]} 修整层，保留所有中途动作、停顿、旋转和伸缩。可一起校正关联层。位移增量以当前画稿的原画坐标计算。不要和 keys 或 hide 同时指定同一层。前后镜若延续同一动作，同步核对交接处。
只有动作本身有误时才按层名替换该层的完整 keys，每层 1–24 帧。[镜内时间比例,相对原画横移,纵移,顺时针角度,缩放,不透明度]，末尾缺省为 0,0,0,1,1。时间比例从 0 到 1 递增。弹性形变可用完整七项，将缩放一项展开为横向缩放、纵向缩放，末项始终是不透明度。一起运动的细节同步调整。不要猜新图层。检查前后镜的起止姿态，改完用 render_proxy 核实实际效果。
位置、倍率和时间都用 JSON 数值。bounds 给出运动层首尾帧的原画外框 [左,上,右,下]，未扣裁切和遮挡。转动时若已连在一起的部件分开，先核对 pivots。可只传 "pivots":{"现有层名":[旋转中心x,旋转中心y]} 让它们绕同一点转动，不必改掉整段姿态。修改只影响本镜。
motion_checks 给出图层运动线索，需对照实际画面。注意角色是否像静止贴纸一样滑动，动作中关节和支撑点能否接上。刚体整体平移、物体离手或有意分开都可能合理，不能仅凭外框关系改镜。
若后镜才登场的道具、已经退场的角色或错放的前景在此镜挡住主体，使用 "hide":["需要在本镜隐藏的已有层名"]，改后看这一镜和下一镜。不要隐藏承载证据、必要说明、主体或关键结果的内容。能直接处理的构图问题由你处理，不能让用户来决定技术操作。
"""


def _art_controls(params: dict) -> dict:
    """Expose bounded controls only for the active, editable illustration."""
    controls = {"camera": params.get("camera", [500, 500, 1]),
                "layers": [layer["id"] for layer in params["layers"]], "motion": {}}
    if "camera_end" in params:
        controls["camera_end"] = params["camera_end"]
    from va.agent.illustration import motion_checks
    from va.sourcing.artwork import layer_bounds, prepare

    layers = prepare(params)["layers"]
    simple = _editable_vertices(layers)
    if simple:
        controls["outlines"] = simple
    if clues := motion_checks(layers, [0, .25, .5, .75, 1]):
        controls["motion_checks"] = clues
    extra = 16
    for layer in layers:
        keys = layer.get("keys") or []
        if keys and keys != [[0, 0, 0, 0, 1, 1]]:
            cost = max(0, len(keys)-2)
            if cost <= extra:
                controls["motion"][layer["id"]] = keys
                extra -= cost
            else:
                controls["motion"][layer["id"]] = [keys[0], keys[-1]]
                controls.setdefault("ends_only", []).append(layer["id"])
            controls.setdefault("bounds", {})[layer["id"]] = [layer_bounds(layer, p) for p in (0, 1)]
            if "pivot" in layer:
                controls.setdefault("pivots", {})[layer["id"]] = layer["pivot"]
    return controls


def _editable_vertices(layers: list[dict]) -> dict:
    """Only isolated strokes or polygons can be reshaped during editorial review."""
    out = {}
    for layer in layers:
        if len(layer["shapes"]) != 1:
            continue
        shape, = layer["shapes"]
        if shape[0] not in ("line", "poly"):
            continue
        points = shape[3:] if shape[0] == "line" else shape[2:]
        if len(points) > 32:
            continue
        out[layer["id"]] = {"kind": shape[0], "points": points}
        if len(out) == 8:
            break
    return out


_OUTLINE_EDIT = """
只有 editable_art.outlines 中列出的独立线条或多边形允许改轮廓。points 是变换前原画顶点，按 x,y 交替。若实测轮廓本身错误，平移和运镜都无法修复时，可在 adjust_illustration 加 "vertices":{"已有层名":[x1,y1,x2,y2,...]}，只替换顶点，保留颜色、线宽、类型和时序。line 需 2–16 个点，poly 需 3–16 个点。按各时刻的实际位置检查端点、转折和遮挡，保持图形本身的含义。保留有意的折线与风格化造型。不得改写真实数据、证据或标识。
"""


def _program_visual(visual: dict) -> bool:
    return (visual.get("type") == "animation" and visual.get("template") == "illustration"
            and isinstance(visual.get("params"), dict) and "program" in visual["params"])


def _program_take(line: dict, clip, sourced: dict) -> bool:
    # Inserts keep the original s_<line> asset id. A later user replacement
    # instead changes the asset id while leaving the saved plan untouched.
    return ((_program_visual(line.get("visual") or {}) or line.get("art_error") == "ProgramError")
            and (not clip or clip.asset_id == f"s_{line['id']}")
            and sourced.get("origin") not in ("insert", "user") and sourced.get("status") != "user")


_COMPOSITIONS = ("program", "cutout")


def _overlay_metadata(visual: dict, used: dict, asset: AssetMeta | None) -> dict:
    """Expose only the adopted composition's public action and proofing note."""
    action = used.get("overlay_action")
    if (visual.get("type") != "ai_image" or used.get("status") != "ready"
            or used.get("origin") not in (None, "generated") or not isinstance(action, str) or not action.strip()):
        return {}
    if asset and used.get("path") and Path(used["path"]).resolve() != Path(asset.path).resolve():
        return {}
    method = used.get("overlay_method", visual.get("overlay_method"))
    if method and (method not in _COMPOSITIONS or method != visual.get("overlay_method", method)
                   or action.strip() != str(visual.get("overlay_action") or "").strip()):
        return {}
    metadata = {"overlay_action": action.strip()}
    if method:
        metadata["overlay_method"] = method
    note = used.get("art_review") or used.get("reason")
    if isinstance(note, str) and note.strip():
        metadata["art_review"] = note.strip()[:320]
    return metadata


def _script_rows(plan: dict, sourcing: dict, ctx: ToolContext | None = None) -> list[dict]:
    """The script as the Editor needs it: what is said, what is shown, where it came from."""
    filled = {r["id"]: r for r in sourcing.get("lines") or []}
    active = {c.id.removeprefix("c_"): c for _, c in ctx.timeline.video_clips()} if ctx else {}
    swaps = {e["asset_id"]: e for e in ctx.events if e.get("tool") == "resource_line" and e.get("asset_id")} if ctx else {}
    lines = plan.get("lines") or []
    if active:
        lines = sorted(lines, key=lambda line: active[line["id"]].tl_start if line["id"] in active else float("inf"))
    rows = []
    for line in lines:
        v = line.get("visual") or {}
        res = filled.get(line["id"], {})
        shown = res.get("generator") or res.get("origin") or res.get("status") or v.get("type")
        if res.get("status") == "fallback":
            shown = "文字卡（原计划的来源都没成功）"
        clip = active.get(line["id"])
        asset = ctx.assets.get(clip.asset_id) if ctx and clip else None
        if asset and (asset.generator or asset.label):
            shown = asset.generator or asset.label
        elif ctx and not clip:
            shown = "时间线无对应主镜"
        rows.append({"line": line["id"], "beat": line.get("beat"), "narration": line.get("narration") or "",
                     "caption": line.get("caption") or "", "planned": v.get("type"), "shown": shown,
                     "what": v.get("text") or v.get("quote") or v.get("description") or v.get("template") or "",
                     "shot_role": line.get("shot_role"), "viewer_task": line.get("viewer_task"),
                     "transition": clip.transition if clip else line.get("transition"), "transition_reason": line.get("transition_reason"),
                     "sound": line.get("sound"), "reason": line.get("reason") or ""})
        if original_only(v) or original_only(res):
            rows[-1]["original_only"] = True
        if line.get("pause_timing"):
            rows[-1]["pause_timing"] = line["pause_timing"]
        if line.get("beat_id"):
            rows[-1]["beat_id"] = line["beat_id"]
        if line.get("sources"):
            rows[-1]["sources"] = line["sources"]
        if v.get("type") in ("animation", "text_card", "quote_card"):
            keys = ("layout", "art_asset", "theme", "kicker", "source", "translation", "focus", "params")
            rows[-1]["planned_layout"] = {k: v[k] for k in keys if v.get(k)}
            if v.get("template") == "illustration":
                artwork = v.get("params") or {}
                layout = rows[-1]["planned_layout"]
                layout.pop("params", None)
                if _program_visual(v):
                    if _program_take(line, clip, res):
                        design = v.get("illustration") or {}
                        layout["illustration"] = {k: design[k] for k in ("scene", "action") if k in design}
                        layout["program_animation"] = True
                else:
                    layout["illustration"] = v.get("illustration") or {}
                    layout["layer_count"] = len(artwork.get("layers") or [])
                    layout["camera"] = artwork.get("camera", [500, 500, 1])
        # A re-sourced shot can have the same generator and a different picture.
        # Never describe the original layout as current after a swap or undo.
        used = res if not clip or clip.asset_id == f"s_{line['id']}" else swaps.get(clip.asset_id, {})
        rights = (asset.rights if asset else {}) or used.get("rights") or {}
        if rights and (clip or not ctx):
            credit = {k: str(rights[k])[:160] for k in ("title", "source", "attribution") if rights.get(k)}
            if basis := (rights.get("extra") or {}).get("match_basis"):
                credit["match_basis"] = str(basis)[:160]
            if credit:
                rows[-1]["picture_source"] = credit
        if clip and shown == "animation:illustration" and not _program_visual(v):
            if used.get("editable_art"):
                rows[-1]["editable_art"] = used["editable_art"]
            elif (clip.asset_id == f"s_{line['id']}" and v.get("template") == "illustration"
                  and (v.get("params") or {}).get("layers")):
                rows[-1]["editable_art"] = _art_controls(v["params"])
        if used.get("layout") and (clip or not ctx):
            rows[-1]["shown_layout"] = {k: used[k] for k in ("layout", "art_asset") if used.get(k)}
        if shown in ("ai_image", "frame_still") and used.get("headline"):
            rows[-1]["headline"] = used["headline"]
        if shown == "ai_image":
            rows[-1].update(_overlay_metadata(v, used, asset))
        if shown == "text_card" and used.get("shown_text"):
            rows[-1]["shown_text"] = used["shown_text"]
        if asset and asset.label:
            rows[-1]["label"] = asset.label
        if clip and ctx:
            rows[-1]["at_s"] = ticks_to_sec(clip.tl_start)
            rows[-1]["duration_s"] = ticks_to_sec(clip.tl_dur)
            if (clip.asset_id or "").startswith("r_"):
                rows[-1]["revision_take"] = clip.asset_id
            if clip.asset_id == v.get("asset") and v.get("type") == "user":
                rows[-1]["shown_asset"] = clip.asset_id
            rows[-1]["current_caption"] = " ".join(
                cue.text for cue in ctx.timeline.captions.cues
                if ctx.timeline.captions.enabled and cue.start < clip.tl_start + clip.tl_dur and cue.end > clip.tl_start)
        if clip and clip.cutaways:
            rows[-1]["cutaways"] = [
                {"source": cut.source, "source_line": cut.source.removeprefix("c_"),
                 "at_s": ticks_to_sec(clip.tl_start + cut.offset), "src_in_s": ticks_to_sec(cut.src_in),
                 "duration_s": ticks_to_sec(cut.duration), "reason": cut.reason}
                for cut in sorted(clip.cutaways, key=lambda c: c.offset)
            ]
    return rows


def script_view(plan: dict, sourcing: dict, ctx: ToolContext | None = None) -> str:
    return json.dumps(_script_rows(plan, sourcing, ctx), ensure_ascii=False, indent=1)


def _watchpoints(plan: dict) -> str:
    """Carry unresolved editorial concerns across the handoff, not internal diagnostics."""
    from va.agent.planner import _EDITORIAL

    watch = []
    read = plan.get("sequence_review")
    if isinstance(read, dict) and read.get("status") == "unavailable":
        watch.append("初版分镜未完成独立审读。请按实际成片连看各镜动作和信息是否接得上，"
                     "有旁白或字幕时再通读上下句，别凭分镜说明判定已经拍到。")
    if isinstance(read, dict) and read.get("sampled_ranges"):
        count = sum(end - start + 1 for start, end in read["sampled_ranges"])
        watch.append(f"初稿仅抽读 {count}/{read['total']} 镜。请按当前粗剪逐页核对，未读部分不能视为通过。")
    if isinstance(read, dict) and read.get("status") == "revise" and read.get("problem"):
        # A new draft can renumber shots. Never point a repair at an old ID.
        for finding in (read, read.get("speech")):
            if not isinstance(finding, dict) or not finding.get("problem"):
                continue
            location = "全片" if (plan.get("repair") or {}).get("accepted") else str(finding.get("line") or "全片")
            watch.append(f"{location}  初稿读起来有个疑点，请看当前版本是否已解决。{str(finding['problem'])[:240]}")
        if read.get("treatment") == "图解":
            watch.append("先连看主要段落。若仍在逐项摆出图形配解说，核对缺失的动作与影响。"
                         "保留用户指定形式。局部修不好就说明具体起止和缺少的过程，标 needs_review。")
    for issue in plan.get("issues") or []:
        if not isinstance(issue, dict) or not issue.get("detail"):
            continue
        code = issue.get("code")
        if code == "READING_RUN" or code not in _EDITORIAL | {
                "REUSED_ACTION", "ART_REVIEW", "PAUSE_SHORT", "PAUSE_UNVERIFIED", "UNKNOWN_SOURCE", "BAD_CUTAWAY"}:
            continue
        segment = " 到 ".join(str(t) for t in (issue.get("from"), issue.get("line")) if t)
        watch.append(f"{segment or '全片'}  {str(issue['detail'])[:320]}")
        if len(watch) >= 6:
            break
    if not watch:
        return ""
    return ("分镜阶段留下的疑点。逐项对照真实画面和当前台词，已解决或刻意安排的不用改。"
            "不能靠补字解决画面或讲述的缺口。\n" + "\n".join(watch) + "\n")


def _story_context(plan: dict) -> str:
    """Keep the reason to cut across several shots visible without repeating the full draft."""
    story = plan.get("story")
    if not isinstance(story, dict):
        return ""
    context = {k: story[k] for k in ("promise", "payoff") if story.get(k)}
    beats = [{k: b[k] for k in ("id", "beat", "before", "discovery", "turn") if b.get(k)}
             for b in story.get("beats") or [] if isinstance(b, dict)]
    if beats:
        context["beats"] = beats
    if not context:
        return ""
    return "段落意图，核对成片有没有让人看到这些变化。\n" + json.dumps(context, ensure_ascii=False) + "\n\n"


class ReviewRenderTool(BaseTool):
    """render_proxy that also hands the per-line frame sheet to the model as an image."""

    name = "render_proxy"
    description = "Render at 540p, run QC and inspect the first batch of labelled shot triptychs."
    parameters = {"type": "object", "properties": {"reason": {"type": "string"}}}

    def __init__(self, plan: dict | None = None, sourcing: dict | None = None):
        self.plan, self.sourcing = plan, sourcing or {}
        self.previous = None

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        version = ctx.timeline.version
        out = ctx.workdir / f"review_v{version}.mp4"
        try:
            result = ctx.renderer.render(ctx.timeline, ctx.assets, out, RenderPlan(proxy=True))
        except Exception as exc:  # noqa: BLE001 - surface ffmpeg errors to the model
            return ToolResult(False, error=f"render failed: {exc}")
        report = ctx.qc_fn(Path(result.path), ctx.timeline)
        payload = {"version": version, "duration_s": round(ticks_to_sec(result.duration_ticks), 2),
                   "qc": report.to_dict()}
        if self.plan:
            fields = ("line", "at_s", "duration_s", "shown", "shown_layout", "shown_asset", "revision_take",
                      "current_caption", "transition", "headline", "shown_text", "editable_art", "picture_source",
                      "overlay_action", "overlay_method")
            current = {row["line"]: {k: row.get(k) for k in fields}
                       for row in _script_rows(self.plan, self.sourcing, ctx)}
            if self.previous is not None:
                payload["changed_shots"] = [row for key, row in current.items() if row != self.previous.get(key)]
            self.previous = current
        shot_frames = {}
        try:
            pages, _ = frame_sheets(Path(result.path), ctx.timeline, ctx.workdir / f"frames_v{version}.jpg",
                                    dense=True, shot_frames=shot_frames)
            payload["frame_pages"] = [str(p) for p in pages]
            payload["frames"] = str(pages[0])
            payload["seen_pages"] = []
        except Exception as exc:  # noqa: BLE001 - frames are best-effort
            payload["frames_error"] = str(exc)[:200]
        ctx.last_render = payload | {"out": str(result.path), "shot_frames": shot_frames}
        # The tool reply remains in history. A permanent "seen_pages: []"
        # contradicts later views, and the provider does not need local paths.
        public = {k: v for k, v in payload.items() if k not in ("frames", "frame_pages", "seen_pages")}
        return ToolResult(True, json.dumps(public, ensure_ascii=False), meta=payload)


def _page_parts(meta: dict) -> list[dict]:
    pages = meta.get("frame_pages") or []
    if not pages:
        return [{"type": "text", "text": "本次抽帧失败，画面尚未核实。" + str(meta.get("frames_error") or "")}]
    start = meta.get("page", 1)
    parts = []
    for i in range(start, min(len(pages), start + PAGES_PER_VIEW - 1) + 1):
        parts.append({"type": "text", "text": f"v{meta['version']} 逐镜抽帧，第 {i}/{len(pages)} 页"})
        parts.append(image_part(pages[i - 1], max_side=1536))
    return parts


def _unseen(render: dict) -> list[int]:
    pages = range(1, len(render.get("frame_pages") or []) + 1)
    return sorted(set(pages) - set(render.get("seen_pages") or []))


class InspectFramesTool(BaseTool):
    name = "inspect_frames"
    description = "Continue to the next unseen batch. Keep relevant findings from this batch in notes."
    parameters = {"type": "object", "properties": {
        "page": {"type": "integer", "minimum": 1},
        "notes": {"type": "string", "description": "本批已核实的镜号、问题和修法。无问题可略。"},
    }, "required": ["page"]}

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        meta = ctx.last_render
        if not meta or meta["version"] != ctx.timeline.version:
            return ToolResult(False, error="timeline changed; call render_proxy first")
        pages = meta.get("frame_pages") or []
        page = args.get("page")
        if type(page) is not int or not 1 <= page <= len(pages):
            return ToolResult(False, error=f"expected page 1..{len(pages)}")
        missing = _unseen(meta)
        if not missing:
            # A local action check can be followed by a single return to
            # its shot context. Do not let blind back-and-forth consume the run.
            last = ctx.events[-1] if ctx.events else {}
            if last.get("tool") != "inspect_action" or not last.get("ok"):
                return ToolResult(False, error="本版已发完全部抽帧，请修正已确认的问题或结束审片。")
        elif page not in missing:
            page = missing[0]
        viewed = range(page, min(len(pages), page + PAGES_PER_VIEW - 1) + 1)
        return ToolResult(True, json.dumps({"pages": list(viewed)}), meta=meta | {"page": page})


class ReviewTools(ToolRegistry):
    """Only offer page navigation while the current render has unseen pages."""

    def __init__(self, tools: list[BaseTool], ctx: ToolContext):
        super().__init__(tools)
        self.ctx = ctx
        self.unseen_takes: set[str] = set()

    def run(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        # A render must actually have reached the reviewer in a subsequent
        # model request. Batch edits to other shots are still allowed.
        rendered = ctx.last_render or {}
        if rendered.get("frame_pages") and not _unseen(rendered):
            self.unseen_takes.clear()
        if name == "resource_line" and isinstance(args, dict):
            clip_id = f"c_{args.get('line')}"
            if any(c.id == clip_id and c.asset_id in self.unseen_takes for _, c in ctx.timeline.video_clips()):
                result = ToolResult(False, error="本镜刚换过画面，请先 render_proxy 看效果，再决定是否撤回。")
                ctx.log(name, args, result)
                return result
        result = super().run(name, args, ctx)
        lid = result.meta.get("resourced")
        # A tool can return a recoverable error in its content. Do not count
        # those calls as edits in the audit or the interrupted-run summary.
        if ctx.events and (result.meta.get("ok") is False or (name == "resource_line" and not lid)):
            ctx.events[-1]["ok"] = False
        if lid:
            self.unseen_takes.add(ctx.timeline.find_clip(f"c_{lid}")[1].asset_id)
        return result

    def schemas(self) -> list[dict]:
        missing = _unseen(self.ctx.last_render or {})
        return [tool.schema() for tool in self.tools.values() if missing or tool.name != "inspect_frames"]


def _action_sheet(video: Path, at: float, out: Path) -> list[float]:
    """Read a CFR proxy in presentation order, including both frames bordering the edit."""
    stream = next(s for s in ffprobe_json(video)["streams"] if s.get("codec_type") == "video")
    fps = float(Fraction(stream["r_frame_rate"]))
    count = int(stream["nb_frames"]) if str(stream.get("nb_frames")).isdigit() else round(float(stream["duration"]) * fps)
    if not count or not 0 <= at <= count / fps:
        raise ValueError(f"at_s must be in the current proxy (0..{count / fps:.3f}s)")
    first = max(0, math.ceil((at - .45) * fps - 1e-8))
    last = min(count - 1, math.floor((at + .45) * fps + 1e-8))
    cut = math.ceil(at * fps - 1e-8)
    # Keep the frames immediately before and after the requested time,
    # then spread remaining samples over the available part of the window.
    left = min(6, cut - first)
    right = min(12 - left, last - cut + 1)
    left = min(12 - right, cut - first)
    numbers = [cut - 1 - round(i * (cut - 1 - first) / max(1, left - 1)) for i in reversed(range(left))]
    numbers += [cut + round(i * (last - cut) / max(1, right - 1)) for i in range(right)]
    if not numbers:
        raise ValueError("no frames in this window")
    w, h = stream["width"], stream["height"]
    scale = min(374 / w, 450 / h, 1.)
    tw, th = max(2, round(w * scale / 2) * 2), max(2, round(h * scale / 2) * 2)
    cols = min(ACTION_COLS, len(numbers))
    sheet = Image.new("RGB", (cols * tw, math.ceil(len(numbers) / cols) * (th + ACTION_LABEL_H)), "#16161a")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=17)
    times = [round(n / fps, 3) for n in numbers]
    with TemporaryDirectory(dir=out.parent) as folder:
        ffmpeg(["-v", "error", "-i", str(video), "-an", "-vf", f"select='{_selection(numbers)}',scale={tw}:{th}",
                "-fps_mode", "vfr", "-frames:v", str(len(numbers)), str(Path(folder) / "%02d.png")], timeout=60)
        for i, t in enumerate(times):
            x, y = (i % cols) * tw, (i // cols) * (th + ACTION_LABEL_H)
            with Image.open(Path(folder) / f"{i + 1:02d}.png") as frame:
                sheet.paste(frame, (x, y))
            draw.text((x + 4, y + th + 2), f"{t:.3f}s", font=font, fill="#ffda81" if numbers[i] == cut else "white")
    sheet.save(out, quality=92)
    return times


class InspectActionTool(BaseTool):
    name = "inspect_action"
    description = "Check up to 12 frames around a specific action or edit in the current proxy. at_s is film time."
    parameters = {"type": "object", "properties": {"at_s": {"type": "number", "minimum": 0}},
                  "required": ["at_s"], "additionalProperties": False}
    remaining: int | None = None

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        render = ctx.last_render
        if not render or render.get("version") != ctx.timeline.version or not render.get("out"):
            return ToolResult(False, error="timeline changed; call render_proxy first")
        at = args.get("at_s")
        if set(args) != {"at_s"} or type(at) not in (int, float) or not 0 <= at < math.inf:
            return ToolResult(False, error="supply only at_s in film seconds")
        if self.remaining is not None:
            if not self.remaining:
                return ToolResult(False, error="Action image limit reached. Check received images before asking for more.")
            self.remaining -= 1
        output = ctx.workdir / f"action_v{ctx.timeline.version}_{len(ctx.events)}.jpg"
        try:
            times = _action_sheet(Path(render["out"]), at, output)
        except Exception as exc:
            return ToolResult(False, error=f"cannot inspect this action: {exc}"[:200])
        data = {"version": ctx.timeline.version, "at_s": at, "times_s": times}
        return ToolResult(True, json.dumps(data), meta={**data, "action_sheet": str(output)})


def _action_recap(history: list[dict], latest: list[dict], out: Path) -> list[dict]:
    """Select real cells from earlier sheets of this render, never interpolated times."""
    if not history or RECAP_FRAMES <= 0:
        return []
    fresh = {t for batch in latest for t in batch["times_s"]}
    cells = {}
    anchors = set()
    for batch in history:
        times = batch["times_s"]
        for i, t in enumerate(times):
            if t not in fresh:
                cells[t] = batch["action_sheet"], i, len(times)
        anchors.add(min(times, key=lambda t: abs(t - batch["at_s"])))
    if not cells:
        return []

    # Preserve inspected moments and interval endpoints before filling gaps.
    # Repeated checks of one edit must not crowd out the rest of the film.
    anchors = (anchors & cells.keys()) | {min(cells), max(cells)}
    chosen = set()
    for pool in (sorted(anchors), sorted(cells.keys() - anchors)):
        n = min(len(pool), RECAP_FRAMES - len(chosen))
        chosen.update(pool[round(i * (len(pool) - 1) / max(1, n - 1))] for i in range(n))
    times = sorted(chosen)
    by_sheet = {}
    for pos, t in enumerate(times):
        path, i, count = cells[t]
        by_sheet.setdefault(path, []).append((pos, i, count))
    cols = min(6, len(times))
    rows = math.ceil(len(times) / cols)
    recap = None
    font = ImageFont.load_default(size=17)
    for path, indices in by_sheet.items():
        with Image.open(path) as sheet:
            for pos, i, count in indices:
                source_cols = min(ACTION_COLS, count)
                w, h = sheet.width // source_cols, sheet.height // math.ceil(count / source_cols)
                left, top = (i % source_cols) * w, (i // source_cols) * h
                frame = sheet.crop((left, top, left + w, top + h - ACTION_LABEL_H))
                frame.thumbnail((240, 226), Image.Resampling.LANCZOS)
                if recap is None:
                    tw, th = max(100, frame.width), frame.height + 24
                    recap = Image.new("RGB", (cols * tw, rows * th), "#16161a")
                    draw = ImageDraw.Draw(recap)
                x, y = pos % cols * tw, pos // cols * th
                recap.paste(frame, (x + (tw - frame.width) // 2, y))
                draw.text((x + 4, y + frame.height + 2), f"{times[pos]:.3f}s", font=font, fill="white")
    recap.save(out, quality=92)
    label = f"v{latest[0]['version']} 同次渲染动作回看图。按时间顺序选取已查画面，非连续。各帧成片秒数 {times}"
    return [{"type": "text", "text": label}, image_part(out, max_side=1536)]


def _picture_issue(tl: Timeline, clip_id: str, scope: set[str] | None) -> str | None:
    """A reused picture controls every excerpt that cites it."""
    if scope is not None:
        allowed = {f"c_{lid}" for lid in scope}
        if clip_id not in allowed:
            return f"the user's feedback is about {sorted(scope)}; leave {clip_id} as it is"
        for _, host in tl.video_clips():
            if host.id not in allowed and any(cut.source == clip_id for cut in host.cutaways):
                return f"{clip_id} is a cutaway source for {host.id}, outside this revision"
    return None


_ACTION_ANIMATIONS = {"illustration", "mechanism", "walkthrough", "vignette", "dialogue"}


def _action_shot(clip, line: dict, meta: AssetMeta | None) -> bool:
    """Use the adopted take, including a previous replacement. Don't assume every video is an action."""
    from va.agent.planner import _MOTION_TASK

    if clip.kind != "video" or line.get("shot_role") in ("title", "quote"):
        return False
    if _MOTION_TASK.search(str(line.get("viewer_task") or "")):
        return True
    source = (meta.generator if meta else "") or ""
    if ((line.get("visual") or {}).get("overlay_action") and source in ("", "ai_image")
            and clip.asset_id == f"s_{line['id']}"):
        return True
    if source:
        return (source == "ai_video" or source.startswith("animation:")
                and source.partition(":")[2] in _ACTION_ANIMATIONS)
    planned = line.get("visual") or {}
    return (planned.get("type") in ("ai_video", "retrieve_video")
            or planned.get("template") in _ACTION_ANIMATIONS)


def _supported_copy(text: str, line: dict, old: str, request: str) -> bool:
    """An unsolicited new overlay on an action has to come from spoken or approved copy."""
    from difflib import SequenceMatcher

    def words(value):
        return re.sub(r"\W", "", str(value or "")).casefold()

    text, old = words(text), words(old)
    if not text or text in {"示意", "模拟", "情景再现", "示意画面", "资料画面", "动画示意"}:
        return True
    if any(text in words(v) for v in (old, line.get("caption"), line.get("narration"), request)):
        return True
    if line.get("sources") and any(text.removeprefix("来源") in words(v) for v in line["sources"]):
        return True
    # Preserve corrections to an existing cue, e.g. an earlier transcript.
    return bool(old and SequenceMatcher(None, text, old, autojunk=False).ratio() >= .8)


def _review_guard(before: Timeline, after: Timeline, plan: dict,
                  assets: dict[str, AssetMeta] | None = None, *, approved_copy: str | None = None,
                  flagged: dict | None = None) -> str | None:
    """Automated edits must not damage otherwise readable or real-time footage."""
    from va.qc.runner import caption_findings

    errors = {(key, i.code): excess for key, excess, i in caption_findings(before)}
    for key, excess, issue in caption_findings(after):
        if excess > errors.get((key, issue.code), 0) + 1e-8:
            return issue.message
    titles = {c.id: c for _, c in before.all_clips() if c.kind == "title"}
    cues = {c.id: c for c in before.captions.cues}
    added = [(c.start, c.end, c.text, cues[c.id].text if c.id in cues else "")
             for c in after.captions.cues if cues.get(c.id) != c]
    for _, c in after.all_clips():
        if c.kind != "title" or titles.get(c.id) == c:
            continue
        added.append((c.tl_start, c.tl_start + c.tl_dur, c.text or "", titles[c.id].text if c.id in titles else ""))
        # An overlay must leave time to read it. A default 96px headline
        # centered across moving footage is rarely an unobtrusive annotation.
        if ticks_to_sec(c.tl_dur) < max(.75, len((c.text or "").strip()) / 8):
            return "overlay too brief to read; shorten or omit it"
        if c.id not in titles and (c.style is None or
                (.32 <= c.style.pos_y <= .68 and c.style.font_size > 64)):
            return "avoid large central overlays on footage; use a short annotation in verified free space"
    lines = {f"c_{ln['id']}": ln for ln in plan.get("lines", [])}
    protected = {c.id: c.asset_id for _, c in before.video_clips()
                 if original_only(lines.get(c.id, {}).get("visual"))}
    if protected and {c.id: c.asset_id for _, c in after.video_clips() if c.id in protected} != protected:
        return "不能直接替换或删除要求原件的镜头。"
    # Direct replacement bypasses the resource tool's provenance, scope,
    # duration and action checks. Only resource_line can swap a take.
    if approved_copy is not None:
        original = {c.id: c.asset_id for _, c in before.video_clips()}
        if {c.id: c.asset_id for _, c in after.video_clips()} != original:
            return "换画面请使用 resource_line，不能直接替换、新增或删除主镜。"
    if approved_copy is not None and plan.get("wordless_art") is True and any(
            text.strip() and not old.strip() for _, _, text, old in added):
        return "用户要求无字动画，请保留无字画面。"
    for start, end, text, old in added:
        compact = re.sub(r"\W", "", text)
        for _, picture in after.video_clips():
            if start >= picture.tl_start + picture.tl_dur or end <= picture.tl_start:
                continue
            meta = (assets or {}).get(picture.asset_id)
            line = lines.get(picture.id, {})
            if (approved_copy is not None and _action_shot(picture, line, meta)
                    and not _supported_copy(text, line, old, approved_copy)):
                if flagged is not None:
                    flagged[picture.id] = picture.asset_id
                return (f"{picture.id} 的新文字没有来自旁白、原字幕、出处或用户原话。"
                        "请修正画面本身，不能用标题或字幕补写动作结果。改不了请标 needs_review。")
            if not meta:
                continue
            if (meta.label.startswith("AI 生成") and
                    re.fullmatch(r"(?:本段|本片)?(?:画面|视频|图片|图像)?由?AI生成(?:画面|视频|图片|图像)?"
                                 r"(?:仅供|仅作)?(?:示意|模拟)?", compact, re.I)):
                return "AI attribution is already embedded; do not add a second label"
            v = line.get("visual") or {}
            if (meta.generator in ("text_card", "quote_card") and meta.generator == v.get("type")
                    and picture.asset_id == f"s_{picture.id.removeprefix('c_')}" and compact
                    and any(compact == re.sub(r"\W", "", str(v.get(k) or ""))
                            for k in ("text", "kicker", "translation", "source", "quote"))):
                return "the card already contains this text"
    if plan.get("real_time"):
        old = {c.id: c.speed for _, c in before.video_clips()}
        if any(c.speed != 1 and c.speed != old.get(c.id) for _, c in after.video_clips()):
            return "real-time playback required"
    return None


def _scope_check(initial: Timeline, scope: set[str]):
    """Freeze the allowed shot intervals at the start of this revision."""
    windows: list[tuple[int, int]] = []
    allowed = {f"c_{lid}" for lid in scope}
    for clip in sorted((c for _, c in initial.video_clips()), key=lambda c: c.tl_start):
        if clip.id not in allowed:
            continue
        start, end = clip.tl_start, clip.tl_start + clip.tl_dur
        if windows and windows[-1][1] == start:
            start = windows.pop()[0]
        windows.append((start, end))

    def inside(start: int, end: int) -> bool:
        return any(a <= start < end <= b for a, b in windows)

    def check(before: Timeline, after: Timeline) -> str | None:
        for track in before.tracks:
            new = after.track(track.id)
            if (track.muted, track.z) != (new.muted, new.z):
                return f"track {track.id} affects the whole film; change only clips in {sorted(scope)}"
        # Check both sides of each change, including deletions and additions.
        # Timing checks also cover split captions and handmade title IDs.
        for old, new in ((before, after), (after, before)):
            clips = {clip.id: (track.id, clip) for track, clip in new.all_clips()}
            for track, clip in old.all_clips():
                if clips.get(clip.id) == (track.id, clip):
                    continue
                if track.type == "video":
                    reason = _picture_issue(initial, clip.id, scope)
                    if reason:
                        return reason
                if not inside(clip.tl_start, clip.tl_start + clip.tl_dur):
                    return f"clip {clip.id} extends outside {sorted(scope)}"
            cues = {cue.id: cue for cue in new.captions.cues}
            for cue in old.captions.cues:
                if cues.get(cue.id) != cue and not inside(cue.start, cue.end):
                    return f"caption {cue.id} extends outside {sorted(scope)}"
        return None

    return check


def _frame_still(ctx: ToolContext, lid: str, spec: dict, target: Path, seconds: float) -> dict:
    """Derive a detail from an adopted, labelled AI take without invoking a provider."""
    from va.sourcing.cards import source_chip

    title = spec.get("headline")
    if title:
        if set(spec) - {"type", "from", "at", "headline", "theme"}:
            raise ValueError("frame_still with a headline keeps the full frame. Omit zoom and focus")
    elif set(spec) - {"type", "from", "at", "zoom", "focus"}:
        raise ValueError("frame_still accepts only from, at, zoom and focus")
    ref = spec.get("from")
    clip = next((c for _, c in ctx.timeline.video_clips() if c.id == f"c_{ref}"), None)
    meta = ctx.assets.get(clip.asset_id) if clip else None
    if (not isinstance(ref, str) or ref == lid or not clip or clip.kind != "video" or not meta
            or meta.generator != "ai_video" or meta.rights or meta.label != "AI 生成" or not Path(meta.path).is_file()):
        raise ValueError("frame_still requires another line's labelled AI video")
    at = float(spec["at"])
    zoom = float(spec.get("zoom", 1.6))
    focus = spec.get("focus", [.5, .5])
    if not isinstance(focus, list) or len(focus) != 2:
        raise ValueError("focus must be [x,y]")
    x, y = map(float, focus)
    if not 0 <= at < ticks_to_sec(clip.tl_dur) or not 1.2 <= zoom <= 2.5:
        raise ValueError("choose at inside the source shot and zoom in [1.2,2.5]")
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("focus must be normalized")
    source = clip.src_in + sec_to_ticks(at * clip.speed)
    if not clip.src_in <= source < min(meta.duration_ticks, clip.src_out or meta.duration_ticks):
        raise ValueError("source time outside the take")
    # Generated takes are short. Select the frame on screen at 'at', even
    # on the last partial frame. Never seek across the shot's out point.
    with TemporaryDirectory(dir=target) as folder:
        temp = Path(folder)
        frame = temp / "detail.png"
        ffmpeg(["-v", "error", "-copyts", "-ss", str(max(0, ticks_to_sec(source) - .25)),
                "-t", "0.5", "-i", meta.path, "-an", "-vf",
                f"select='between(t,{ticks_to_sec(clip.src_in)},{ticks_to_sec(source)})',reverse",
                "-frames:v", "1", str(frame)], timeout=60)
        with Image.open(frame) as im:
            w, h = im.size
            if title:
                from va.sourcing.graphic import render_frame_title

                out = render_frame_title(title, frame, target / "title.mp4", seconds, im.size, theme=spec.get("theme"))
                return {"status": "ready", "path": str(out), "origin": "generated", "generator": "frame_still",
                        "label": "AI 生成 · 视频取帧", "source_line": ref, "source_s": ticks_to_sec(source),
                        "headline": title.strip()}
            cw, ch = round(w / zoom), round(h / zoom)
            left = max(0, min(w - cw, round(x * w - cw / 2)))
            top = max(0, min(h - ch, round(y * h - ch / 2)))
            with Image.open(source_chip("AI 生成", temp / "chip.png", size=im.size)) as chip:
                _, _, right, bottom = chip.getbbox()
                if left < right + 4 and top < bottom + 4:
                    raise ValueError("crop includes old label; focus further down/right or increase zoom")
                detail = im.crop((left, top, left + cw, top + ch)).resize(im.size, Image.Resampling.LANCZOS)
                detail.paste(chip, mask=chip)
                out = target / "detail.png"
                detail.save(out)
    return {"status": "ready", "path": str(out), "origin": "generated", "generator": "frame_still",
            "label": "AI 生成 · 视频取帧", "source_line": ref, "source_s": ticks_to_sec(source)}


def _project_images(fill_line, ctx: ToolContext) -> set[str]:
    """Use the same image ids as sourcing, including photos not used on the timeline yet."""
    bound = (getattr(fill_line, "keywords", None) or {}).get("user_images")
    if isinstance(bound, dict):
        return {key for key, path in bound.items() if isinstance(key, str) and path}
    # Legacy callbacks only expose the timeline's original assets.
    return {aid for aid, meta in ctx.assets.items() if meta.kind == "image" and not
            (meta.generator or meta.rights or meta.label or aid.startswith(("s_", "r_")))}


def _affordable(fill_line, seconds: float = 4.) -> list[str]:
    """Mirror sourcing's duration and price estimates without reserving or spending money."""
    from va.sourcing.execute import AIBudget, video_seconds

    bound = getattr(fill_line, "keywords", None) or {}
    provider = bound.get("minimax")
    if not bound.get("allow_paid") or provider is None:
        return []
    budget = getattr(provider, "budget", None)
    if budget is None:
        return ["ai_image", "ai_video"]
    if isinstance(budget, AIBudget):
        return budget.affordable(seconds)
    # Legacy callbacks expose a dollar cap and optional price overrides.
    remaining = budget.max_usd - budget.spent
    prices = {"ai_image": getattr(budget, "IMAGE_EACH", AIBudget.IMAGE_EACH),
              "ai_video": getattr(budget, "VIDEO_PER_SEC", AIBudget.VIDEO_PER_SEC) * video_seconds(seconds)}
    return [kind for kind, cost in prices.items() if remaining + 1e-9 >= cost]


def _pose_numbers(vector):
    """Some tool APIs return numeric array elements as strings. Keep all artwork limits."""
    if not isinstance(vector, list) or len(vector) > 7:
        raise ValueError("请按规定长度填写数值数组。")
    return [float(v) if (isinstance(v, str) and len(v) <= 32
                         and re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", v))
            else v for v in vector]


class ResourceLineTool(BaseTool):
    """Swap the picture of one line for a different source; the clip keeps its place and length."""

    name = "resource_line"
    description = (
        "Get a different picture for one line and put it in place of the current one. "
        "visual uses the plan's visual schema: retrieve_image/retrieve_video {subject, query, description}, "
        "animation {template, params}, text_card {text, kicker?, focus?}, quote_card {quote, translation?, source?, focus?}, "
        "adjust_illustration using the available controls only for shots with editable_art, "
        "text_card, count_up, dot_grid and 2-3 item bar_compare support visual.layout (photo or poster) "
        "and visual.art_asset (project image id, required for photo). "
        "frame_still {from, at, zoom?, focus?} (local detail) or {from, at, headline, theme?} (full-frame title) "
        "from another labelled AI video, at in shot seconds, "
        "ai_image {prompt, headline? (up to 20 characters), theme?} or ai_video {prompt} "
        "(only if AI was approved). Returns what was used, or why nothing worked."
    )
    parameters = {
        "type": "object",
        "properties": {
            "line": {"type": "string", "description": "line id, e.g. l3"},
            "visual": {"type": "object"},
            "why": {"type": "string"},
        },
        "required": ["line", "visual"],
    }

    def __init__(self, plan: dict, fill_line, out_dir: Path, scope: set[str] | None = None,
                 *, sourcing: dict | None = None, questions: NoteQuestionTool | None = None,
                 automatic: bool = True, fixed_camera: bool = False):
        self.lines = {ln["id"]: ln for ln in plan.get("lines") or []}
        self.sourced = {f"s_{row['id']}": row for row in (sourcing or {}).get("lines") or []}
        self.local_visuals = bool(plan.get("local_visuals"))
        self.wordless_art = plan.get("wordless_art") is True
        self.no_stock = bool(plan.get("no_stock"))
        self.excluded_generation = plan.get("excluded_generation") or []
        self.real_time = bool(plan.get("real_time"))

        self.fill_line = fill_line
        self.out_dir = out_dir
        self.scope = scope  # when the user named lines, only those may get a new picture
        self.questions = questions
        self.automatic = automatic
        self.fixed_camera = fixed_camera
        self.art_takes: dict[str, dict] = {}
        self.searches: dict[str, int] = {}

    def _adjust_art(self, ctx: ToolContext, line: dict, clip, edit: dict) -> dict:
        """Adjust the active illustration using only the exposed layers and controls."""
        from va.agent.illustration import proof
        from va.sourcing.artwork import prepare

        source = ctx.assets.get(clip.asset_id)
        if not source or source.generator != "animation:illustration":
            raise ValueError("当前主镜不是原创插画。")
        art = self.art_takes.get(clip.asset_id)
        if clip.asset_id == f"s_{line['id']}" and (line.get("visual") or {}).get("template") == "illustration":
            art = line["visual"].get("params")
        if not art or "program" in art or not art.get("layers"):
            raise ValueError("当前版本无可编辑图层，请保留画面。")
        controls = {"keys", "offsets", "bindings", "pivots", "hide", "vertices"}
        if edit.keys() - controls - {"type", "camera"} or not (
                "camera" in edit or any(edit.get(k) for k in controls)):
            raise ValueError("只允许改 camera、keys、offsets、bindings、pivots、vertices 或 hide。")
        original = prepare(art)
        params = prepare(original)
        if "camera" in edit:
            if self.fixed_camera:
                raise ValueError("已锁定机位，只能改动作。")
            params["camera"] = _pose_numbers(edit["camera"])
            params.pop("camera_end", None)
        keys = edit.get("keys", {})
        layers = {layer["id"]: layer for layer in params["layers"]}
        vertices = edit.get("vertices", {})
        if vertices or not isinstance(vertices, dict):
            editable = _editable_vertices(params["layers"])
            if not isinstance(vertices, dict) or vertices.keys() - editable.keys():
                raise ValueError("只能修改 outlines 中已列出的轮廓。")
            for name, points in vertices.items():
                shape = layers[name]["shapes"][0]
                start = 3 if shape[0] == "line" else 2
                if (not isinstance(points, list) or not (4 if start == 3 else 6) <= len(points) <= 32
                        or len(points) % 2 or not all(type(v) in (int, float) for v in points)):
                    raise ValueError("vertices 需要 2 至 16 对原画坐标，多边形至少 3 对。")
                shape[start:] = points
        if not isinstance(keys, dict) or keys.keys() - layers.keys() or not all(keys.values()):
            raise ValueError("请按当前 layers 中的层名填写非空关键帧。")
        for name, poses in keys.items():
            if not isinstance(poses, list) or len(poses) > 24:
                raise ValueError("每层只能有 1 至 24 帧。")
            layers[name]["keys"] = [_pose_numbers(k) for k in poses]
        offsets = edit.get("offsets", {})
        if not isinstance(offsets, dict) or offsets.keys() - layers.keys() or offsets.keys() & keys.keys():
            raise ValueError("offsets 只接受已有层名，同一层不能同时替换 keys。")
        for name, delta in offsets.items():
            values = _pose_numbers(delta)
            if len(values) != 2 or not all(type(v) in (int, float) and -2200 <= v <= 2200 for v in values):
                raise ValueError("offsets 需要两个有限的原画位移量。")
            for pose in layers[name]["keys"]:
                pose[1] += values[0]
                pose[2] += values[1]
        pivots = edit.get("pivots", {})
        if not isinstance(pivots, dict) or pivots.keys() - layers.keys():
            raise ValueError("旋转中心只能使用当前画面中的层名。")
        for name, pivot in pivots.items():
            layers[name]["pivot"] = _pose_numbers(pivot)
        hidden = edit.get("hide", [])
        if (not isinstance(hidden, list) or len(hidden) > len(layers)
                or not all(isinstance(name, str) and name in layers for name in hidden)
                or set(hidden).intersection(keys.keys() | pivots.keys() | offsets.keys() | vertices.keys())):
            raise ValueError("hide 只能填写本镜无需动作的已有层名。")
        for name in hidden:
            layers[name]["keys"] = [[0, 0, 0, 0, 1, 0]]
        params = prepare(params)
        if "bindings" in edit:
            from va.sourcing.art_constraints import align

            params = align(params, edit["bindings"])
        if params == original:
            raise ValueError("动作和机位没有变化。")
        _, defects = proof({line["id"]: params}, (ctx.timeline.format.width, ctx.timeline.format.height))
        if defects:
            raise ValueError("。".join(defects))
        return {"type": "animation", "template": "illustration", "params": params, "illustrative": True}

    def _layout(self, ctx: ToolContext, clip, original: dict, visual: dict) -> str | None:
        from va.sourcing.graphic import supported

        if isinstance(visual.get("params"), dict) and {"layout", "art_asset"}.intersection(visual["params"]):
            return "put layout and art_asset in visual, outside params"
        if "layout" not in visual and supported(visual):
            # A wording correction should not lose the approved art. After a
            # replacement, use the active take, never an earlier/undone design.
            generator = "text_card" if visual["type"] == "text_card" else f"animation:{visual.get('template')}"
            if (clip.asset_id or "").startswith("r_"):
                original = next((e for e in reversed(ctx.events) if e.get("asset_id") == clip.asset_id), {})
                same = original.get("used") == generator
            elif clip.asset_id in self.sourced:
                original = self.sourced[clip.asset_id]
                same = original.get("generator") == generator
            else:
                same = original.get("type") == visual["type"] and original.get("template") == visual.get("template")
            if same and original.get("layout"):
                visual["layout"] = original["layout"]
                if original.get("art_asset"):
                    visual.setdefault("art_asset", original["art_asset"])
        layout, art = visual.get("layout"), visual.get("art_asset")
        if layout in (None, ""):
            if art not in (None, ""):
                return "art_asset needs a photo or poster layout"
            visual.pop("layout", None)
            visual.pop("art_asset", None)
        elif layout not in ("photo", "poster") or not supported(visual):
            return "layout supports photo or poster on text_card, count_up, dot_grid or 2-3 item bar_compare only"
        elif art in (None, "") and layout == "poster":
            visual.pop("art_asset", None)
        elif not isinstance(art, str) or art not in _project_images(self.fill_line, ctx):
            return "art_asset must name an available project image for this layout"
        return None

    @staticmethod
    def _slot(ctx: ToolContext, lid: str, clip) -> int:
        """Ticks this line's picture must cover: up to the next line's picture (or the end).

        The clip's own length is not enough: a broken source can shrink it to a frame."""
        starts = sorted(c.tl_start for c in ctx.timeline.tracks[0].clips if c.tl_start > clip.tl_start)
        end = starts[0] if starts else ctx.timeline.compute_duration()
        return max(clip.tl_dur, end - clip.tl_start)

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        lid = str(args.get("line") or "")
        line = self.lines.get(lid)
        clip_id = f"c_{lid}"
        clip = next((c for t in ctx.timeline.tracks for c in t.clips if c.id == clip_id), None)
        if line is None or clip is None:
            return ToolResult(False, error=f"no line {lid!r} on the timeline")
        reason = _picture_issue(ctx.timeline, clip_id, self.scope)
        if reason:
            return ToolResult(False, error=reason)
        # The lower-level replacement op would reject this after sourcing.
        # Avoid spending a search or generation on an unusable take.
        if any(t.id == "original" and c.id == f"live_{lid}" for t, c in ctx.timeline.audio_clips()):
            return ToolResult(False, error=f"{clip_id} has linked production sound; ask before replacing it")
        visual = dict(args["visual"]) if isinstance(args.get("visual"), dict) else {}
        prior = line.get("visual") or {}
        if self.automatic and _program_take(line, clip, self.sourced.get(f"s_{lid}", {})):
            return ToolResult(False, error="程序动画需在绘制阶段返修。保留本镜，记录具体问题与成片秒数。")
        protected = original_only(prior) or original_only(self.sourced.get(f"s_{lid}"))
        if protected:
            if prior.get("type") not in ("retrieve_image", "retrieve_video") or visual.get("type") != prior["type"]:
                return ToolResult(False, error="本镜必须保留指定原件。仅检索镜可以重新查找同类型的原件。")
            # A fresh query may improve recall, but keep the original event
            # description and its constraints when ranking the new results.
            visual = {**prior, "original_only": True, "fallbacks": []}
            query = args["visual"].get("query")
            if isinstance(query, str) and query.strip():
                visual["query"] = query.strip()
                visual["description"] = " ".join(str(prior.get(k) or "") for k in ("query", "description")).strip()
        if visual.get("type") in self.excluded_generation:
            return ToolResult(False, error="this generation source was disabled in the brief")
        if not visual.get("type"):
            return ToolResult(False, error="visual.type is required (retrieve_image, retrieve_video, animation, "
                                           "text_card, quote_card, ai_image, ai_video, frame_still)")
        if visual.get("type") == "user":
            return ToolResult(False, error="user footage is placed by the plan; pick another source type")
        adjusted = visual["type"] == "adjust_illustration"
        if "overlay_action" in visual or "overlay_method" in visual:
            return ToolResult(False, error="生成底图与活动前景在分镜阶段设计，审片无法重新绘制这组合成。")
        if adjusted:
            try:
                visual = self._adjust_art(ctx, line, clip, visual)
            except (ValueError, TypeError) as exc:
                return ToolResult(False, error=f"无法调整原画。{exc}")
        elif visual["type"] == "animation" and visual.get("template") == "illustration":
            return ToolResult(False, error="审片仅能用 adjust_illustration 修改本镜已有画稿。")
        action = self.automatic and _action_shot(clip, line, ctx.assets.get(clip.asset_id))
        if action and (visual["type"] in ("ai_image", "retrieve_image", "frame_still", "quote_card", "text_card")
                       or visual["type"] == "animation" and visual.get("template") not in _ACTION_ANIMATIONS):
            return ToolResult(False, error="这镜需要看见动作，请保留动作过程，不能换成静图、文字或图表。")
        if visual.get("headline"):
            from va.media.captions import PRODUCTION_NOTE
            title = visual["headline"]
            if (visual["type"] not in ("ai_image", "frame_still") or not isinstance(title, str)
                    or not 0 < len(title.strip()) <= 20 or PRODUCTION_NOTE.search(title.strip())):
                return ToolResult(False, error="headline requires ai_image or frame_still and a 1–20 character title")
        if line.get("shot_role") == "footage" and visual["type"] in ("text_card", "quote_card", "animation"):
            return ToolResult(False, error="this shot needs footage; keep the same subject and action or ask the user")
        if problem := self._layout(ctx, clip, line.get("visual") or {}, visual):
            return ToolResult(False, error=problem)
        excluded = self.excluded_generation
        if action:
            # A video search can silently fall through to an image search or
            # paid image generation. Exclude those before reserving budget.
            excluded = sorted(set(excluded) | {"retrieve_image", "ai_image", "text_card", "quote_card"})
        if self.questions and self.questions.waiting:
            # Check before creating a take or even attempting a search. A
            # search description can also be used as an automatic AI fallback.
            if reason := self.questions.picture_issue(ctx.timeline, clip_id, visual):
                return ToolResult(False, error=reason)
            excluded = sorted(set(excluded) | {"ai_image", "ai_video"})
        if line.get("shot_role") and visual["type"] == "quote_card":
            original = line.get("visual") or {}
            if not original.get("quote") or original["quote"] != visual.get("quote"):
                return ToolResult(False, error="a new quote needs verification against the original material")
            visual["source"] = original.get("source")
        slot = self._slot(ctx, lid, clip)
        if (visual["type"] in ("ai_image", "ai_video") and getattr(self.fill_line, "keywords", None)
                and visual["type"] not in _affordable(self.fill_line, ticks_to_sec(slot))):
            return ToolResult(False, error="generation not approved or remaining budget too low for this shot")
        if visual.get("type") in ("text_card", "quote_card", "animation"):
            visual.setdefault("theme", (line.get("visual") or {}).get("theme", "cinema"))
        if visual["type"] in ("retrieve_image", "retrieve_video"):
            if self.searches.get(lid, 0) >= 2:
                return ToolResult(False, error="本镜已检索两次。保留最合适的版本，说明缺少的动作，不再重搜。")
            self.searches[lid] = self.searches.get(lid, 0) + 1
        attempt = {**line, "_offline": self.local_visuals, "_no_stock": self.no_stock,
                   "_wordless_art": self.wordless_art,
                   "visual": visual if protected else {**visual, "fallbacks": []}, "est_sec": ticks_to_sec(slot),
                   "_excluded_generation": excluded,
                   "_size": [ctx.timeline.format.width, ctx.timeline.format.height]}
        # Keep previous versions' files intact, even when replacing the same line twice.
        target = self.out_dir / f"take_{len(ctx.events) + 1:03d}"
        target.mkdir(parents=True, exist_ok=True)
        if visual["type"] == "frame_still":
            try:
                res = _frame_still(ctx, lid, visual, target, ticks_to_sec(slot))
            except (ValueError, KeyError, TypeError, OSError, RuntimeError, OverflowError) as exc:
                return ToolResult(False, error=f"cannot reuse video detail: {exc}")
        else:
            res = self.fill_line(attempt, target)
        if res.get("status") != "ready":
            return ToolResult(True, json.dumps({"ok": False, "line": lid, "attempts": res.get("attempts")},
                                               ensure_ascii=False))
        if protected and (generated_picture(res) or res.get("origin") != "retrieved"
                          or not (res.get("rights") or {}).get("page")):
            return ToolResult(False, error="无法核对原件的来源，已保留原镜头。")
        path = Path(res["path"])
        aid = f"r_{lid}_v{ctx.timeline.version + 1}"
        if aid in ctx.assets:  # another take after undo can reuse this version number
            aid = f"{aid}_{len(ctx.events) + 1}"
        from va.agent.assemble import _asset_from_file

        meta = _asset_from_file(aid, path)
        if action and meta.kind != "video":
            return ToolResult(False, error="取回的只有静图，不能交代这个动作。已保留原镜头。")
        meta.generator = str(res.get("generator") or res.get("origin") or "")
        meta.rights = dict(res.get("rights") or {})
        meta.label = str(res.get("label") or "")
        op = {"op": "replace_asset", "clip": clip_id, "asset_id": aid, "src_in": 0, "src_out": slot}
        if meta.kind == "video":
            # the clip fills its slot (voice and captions are timed to it); a short source is slowed
            # down like in assemble, and one too short even at half speed is refused
            from va.agent.assemble import MIN_SPEED

            start = max(0, sec_to_ticks(float(res.get("in") or 0)))
            available = meta.duration_ticks - start
            if available < slot * (1 if self.real_time else MIN_SPEED):
                return ToolResult(True, json.dumps({"ok": False, "line": lid,
                                                    "reason": f"new clip is {ticks_to_sec(available):.1f}s, "
                                                              f"slot is {ticks_to_sec(slot):.1f}s"}, ensure_ascii=False))
            op["src_in"] = start
            op["src_out"] = start + min(slot, available)
            op["speed"] = min(1.0, available / slot)
        ctx.assets[aid] = meta
        applied = ctx.store.apply([op])
        if not applied.ok:
            del ctx.assets[aid]
            return ToolResult(True, json.dumps(applied.to_dict(), ensure_ascii=False))
        ctx.last_render = None
        used = res.get("generator") or res.get("origin")
        layout = {k: res[k] for k in ("layout", "art_asset", "headline", "shown_text") if res.get(k)}
        if adjusted and used == "animation:illustration":
            self.art_takes[aid] = visual["params"]
            layout["editable_art"] = _art_controls(visual["params"])
        ctx.events.append({"tool": "resource_line", "line": lid, "why": args.get("why"),
                           "used": used, "asset_id": aid, "path": str(path), **layout})
        return ToolResult(True, json.dumps({"ok": True, "line": lid, "used": used, **layout,
                                            "rights": res.get("rights"), "version": ctx.timeline.version},
                                           ensure_ascii=False), meta={"resourced": lid, "result": res})


class UndoTool(BaseTool):
    name = "undo"
    description = "Go back to the previous timeline version (undo your last change)."
    parameters = {"type": "object", "properties": {}}

    def __init__(self, questions: NoteQuestionTool | None = None):
        self.questions = questions

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        store = ctx.store
        if len(store.versions) < 2:
            return ToolResult(False, error="nothing to undo")
        if self.questions and (reason := self.questions.check(ctx.timeline, store.versions[-2])):
            return ToolResult(False, error=reason)
        store.versions.pop()
        store.timeline = store.versions[-1].model_copy(deep=True)
        # A new edit after undo can reuse the previous version number.
        ctx.last_render = None
        return ToolResult(True, json.dumps({"version": store.timeline.version}))


class _QuestionsFirst:
    """Register all decisions in a parallel tool batch before any side effects."""

    def __init__(self, llm: LLM):
        self.llm = llm

    def chat(self, *args, **kwargs):
        response = self.llm.chat(*args, **kwargs)
        if any(c.name == "ask_user" for c in response.tool_calls):
            return replace(response, tool_calls=sorted(response.tool_calls, key=lambda c: c.name != "ask_user"))
        return response


class NoteQuestionTool(BaseTool):
    """Keep pending decisions separate from the new questions persisted by this round."""

    name = "ask_user"
    description = ("Ask before making a decision only the user can make. Give 2–4 concrete options. "
                   "Affected shots stay unchanged and paid generation pauses until the user replies.")
    parameters = {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "lines": {"type": "array", "items": {"type": "string"},
                      "description": "All affected line ids. Empty only for a whole-film decision."},
            "options": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4},
            "why": {"type": "string"},
        },
        "required": ["question", "options"],
    }
    barrier = False

    def __init__(self, pending: list[Question] | None = None):
        self.pending = [q for q in pending or [] if q.status == "open"]
        self.questions: list[Question] = []
        self.incomplete = False

    @property
    def waiting(self) -> bool:
        return bool(self.pending or self.incomplete)

    def _editable(self, tl: Timeline) -> set[str]:
        if self.incomplete:
            return set()
        lines = {c.id.removeprefix("c_") for _, c in tl.video_clips()}
        waiting = set()
        for q in self.pending:
            refs = {r[5:] for r in [q.subject, *q.affects] if r.startswith("line:")}
            if not refs or not refs <= lines:
                return set()
            waiting.update(refs)
        return lines - waiting

    @staticmethod
    def _protected_assets(tl: Timeline, allowed: set[str]) -> set[str]:
        return {c.asset_id for _, c in tl.video_clips() if c.asset_id and c.id.removeprefix("c_") not in allowed}

    def picture_issue(self, tl: Timeline, clip_id: str, visual: dict) -> str | None:
        allowed = self._editable(tl)
        source = visual.get("from")
        params = visual.get("params") if isinstance(visual.get("params"), dict) else {}
        assets = self._protected_assets(tl, allowed)
        if (_picture_issue(tl, clip_id, allowed) or source and source not in allowed
                or any(a in assets for a in (visual.get("art_asset"), visual.get("backup_asset"), params.get("asset")))):
            return "这段画面正在等用户确认，请保留原样，不要用作其他镜头的素材。"
        if visual.get("type") in ("ai_video", "ai_image"):
            return "还有待确认的问题，暂不生成新的付费画面。"
        return None

    def check(self, before: Timeline, after: Timeline) -> str | None:
        """Check real affected intervals, including captions, audio and undo."""
        if not self.waiting:
            return None
        allowed = self._editable(before)
        if _scope_check(before, allowed)(before, after):
            return "这次修改会影响待确认的片段，请先检查其他镜头。"
        protected = self._protected_assets(before, allowed)
        used = {c.id: c.asset_id for _, c in before.video_clips()}
        if any(c.asset_id in protected and used.get(c.id) != c.asset_id for _, c in after.video_clips()):
            return "这份画面还在等用户确认，暂时不能用到其他镜头。"
        return None

    def run(self, ctx: ToolContext, args: dict) -> ToolResult:
        from va import activity

        text = args.get("question") if isinstance(args, dict) else None
        if not isinstance(text, str) or not text.strip():
            # Providers sometimes truncate tool arguments. Never let an
            # unreadable question authorize the rest of the tool batch.
            self.incomplete = True
            return ToolResult(False, error="未收到完整问题。请重新调用 ask_user，先不要修改或生成画面。")
        text = text.strip()
        self.incomplete = False
        values = args.get("options")
        values = values if isinstance(values, list) else []
        labels = list(dict.fromkeys(s.strip() for s in values if isinstance(s, str) and s.strip()))[:4]
        # A malformed options list must not discard a real consent question.
        # The review page also accepts a written answer.
        if len(labels) < 2:
            labels = []
        refs = args.get("lines") or args.get("line") or []
        refs = refs if isinstance(refs, list) else [refs]
        lines = list(dict.fromkeys(str(x).strip().removeprefix("line:").removeprefix("c_") for x in refs))
        if not set(lines) <= {c.id.removeprefix("c_") for _, c in ctx.timeline.video_clips()}:
            lines = []  # ambiguous scope cannot authorize an edit anywhere
        affects = [f"line:{x}" for x in lines]
        for old in self.pending:
            if old.text == text and set(old.affects) == set(affects):
                return ToolResult(True, json.dumps({"recorded": old.id, "waiting": True}))
        q = Question(id=f"r{len(self.questions) + 1:02d}",
                     subject=f"line:{lines[0]}" if lines else "review", affects=affects,
                     stage="g3", asked_by="editor(review)", text=text, why=str(args.get("why") or ""),
                     options=[Option(id=f"o{i + 1}", label=label) for i, label in enumerate(labels)],
                     default="", allow_delegate=False, rework_cost="medium")
        self.pending.append(q)
        self.questions.append(q)
        activity.question(q.text)
        return ToolResult(True, json.dumps({"recorded": q.id, "waiting": True,
                                            "note": "保留待确认的片段，继续检查其他问题。"}, ensure_ascii=False))


class ReviewFinishTool(FinishTool):
    """Keep observations separate from user questions and the public summary."""

    parameters = {**FinishTool.parameters, "properties": {
        **FinishTool.parameters["properties"],
        "findings": {"type": "array", "items": {"type": "object", "properties": {
            "line": {"type": "string"}, "kind": {"enum": ["picture", "text"], "type": "string"},
            "problem": {"type": "string", "maxLength": 320},
        }, "required": ["line", "kind", "problem"]}},
        "resolutions": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "verdict": {"enum": ["fixed", "false_positive"], "type": "string"},
            "at_s": {"type": "number"}, "evidence": {"type": "string", "minLength": 6, "maxLength": 320},
        }, "required": ["id", "verdict", "at_s", "evidence"]}},
    }}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _records(payload: dict, key: str) -> list[dict]:
    rows = payload.get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _review_key(plan: dict, timeline: Timeline) -> str:
    # The assembler uses project_id="animatic" for many unrelated films.
    return _digest([timeline.project_id, plan.get("project_id"), plan.get("direction_id"), plan.get("title")])


def _shot_tasks(plan: dict) -> dict:
    return {line["id"]: _digest([line.get("beat_id"), line.get("viewer_task") or line.get("narration")])
            for line in plan.get("lines") or [] if isinstance(line, dict) and isinstance(line.get("id"), str)}


def _legacy_findings(summary: str, timeline: Timeline) -> list[dict]:
    """Only migrate explicitly pending, numbered observations from a public needs_review summary."""
    ordered = sorted((clip for _, clip in timeline.video_clips()), key=lambda c: c.tl_start)
    pending = re.compile(r"(?<![无不])(?:需(?:要)?|待)(?:继续)?(?:处理|复核|修复|修改|调整|补拍|解决)"
                         r"|(?:未|没有|未能)(?:解决|修复|处理|生效|修好)")
    result = []
    section = False
    for sentence in re.split(r"[。！？\n]", summary):
        # A labelled list may follow a sentence about successful fixes. Don't
        # interpret the earlier shot numbers, or a routine listening reminder.
        heading = re.search(r"(?<![无不])(?:需(?:要)?|待)(?:处理|复核|修复|修改|调整|解决)\s*[:：]", sentence)
        section = bool(heading or (section and re.match(r"\s*(?:另有|另外|还有|以及)?\s*第", sentence)))
        if heading:
            sentence = sentence[heading.end():]
        for item in re.split(r"[；;](?=\s*第)|[，,]但(?=第)", sentence):
            if not section and not pending.search(item):
                continue
            shot = re.search(r"第\s*(\d{1,4})\s*镜", item)
            if not shot or not 1 <= int(shot[1]) <= len(ordered):
                continue
            line = ordered[int(shot[1]) - 1].id.removeprefix("c_")
            problem = item[shot.end():].strip(" ，,：:")
            if re.search(r"回听|声音|音频|音乐|音效|授权|隐私|许可|版权", problem):
                continue
            if problem and not re.match(r"已(?:经)?(?:修|改|调整|解决|处理|确认)", problem):
                result.append({"line": line, "kind": "text" if "字幕" in problem else "picture",
                               "problem": problem[:320]})
    return result


def load_previous_review(out: Path) -> dict | None:
    """Read the existing cut before reassembly overwrites its timeline. Never consult model traces."""
    try:
        old = json.loads((out / "review.json").read_text(encoding="utf-8"))
        if not isinstance(old, dict):
            return None
        if "review_key" in old:
            return {key: old.get(key) for key in ("review_key", "findings", "resolutions")}
        if old.get("status") != "needs_review" or not isinstance(old.get("summary"), str):
            return None
        plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
        cut = json.loads((out / "animatic.json").read_text(encoding="utf-8"))
        timeline = Timeline.model_validate(cut["timeline"])
        if isinstance(plan, dict):
            tasks = _shot_tasks(plan)
            rows = [dict(row, task=tasks[row["line"]]) for row in _legacy_findings(old["summary"], timeline)
                    if row["line"] in tasks]
            return {"review_key": _review_key(plan, timeline), "findings": rows}
    except (KeyError, TypeError, ValueError, OSError):
        return None


def _shot_proof(ctx: ToolContext, lid: str, kind: str, hashes: dict) -> dict:
    """Compare the local edit and the rendered pixels. Moving a file or retiming another shot isn't a fix."""
    samples = (ctx.last_render or {}).get("shot_frames", {}).get(lid)
    clips = {clip.id: clip for _, clip in ctx.timeline.video_clips()}
    clip = clips.get(f"c_{lid}")
    if not clip or not samples:
        return {}
    if kind == "text":
        start, end = clip.tl_start, clip.tl_start + clip.tl_dur
        caps = ctx.timeline.captions
        content = [(cue.text, cue.start - start, cue.end - start, caps.style.model_dump())
                   for cue in caps.cues if caps.enabled and caps.burn_in and cue.end > start and cue.start < end]
        content.extend((c.text, c.tl_start - start, c.tl_dur, c.style and c.style.model_dump())
                       for _, c in ctx.timeline.overlay_clips() if c.tl_start < end and c.tl_start + c.tl_dur > start)
    else:
        def source(picture):
            path = ctx.assets[picture.asset_id].path
            if path not in hashes:
                with Path(path).open("rb") as f:
                    hashes[path] = hashlib.file_digest(f, "sha256").hexdigest()
            return hashes[path], picture.model_dump(include={
                "kind", "src_in", "src_out", "tl_dur_ticks", "speed", "camera", "transform",
                "filters", "opacity", "fade_in", "fade_out", "transition"})

        try:
            content = [source(clip)] + [(cut.offset, cut.src_in, cut.duration, source(clips[cut.source]))
                                        for cut in clip.cutaways]
        except (KeyError, OSError):
            return {}
    return {"input": _digest(content), "frames": _digest([stamp for _, stamp in samples])}


class _ReviewFindings:
    """Carry only matching shot tasks, retaining unresolved items outside a targeted revision."""

    def __init__(self, ctx: ToolContext, plan: dict, sourcing: dict, rows: list[dict],
                 previous: dict | None, scope: set[str] | None):
        self.ctx, self.scope = ctx, scope
        self.key = _review_key(plan, ctx.timeline)
        self.tasks = _shot_tasks(plan)
        sourced = {row["id"]: row for row in sourcing.get("lines") or []}
        clips = {c.id: c for _, c in ctx.timeline.video_clips()}
        self.programs = {row["id"] for row in plan.get("lines") or []
                         if _program_take(row, clips.get(f"c_{row['id']}"), sourced.get(row["id"], {}))}
        self.overlays = {row["line"]: (row["overlay_method"], row["art_review"]) for row in rows
                         if row.get("overlay_method") in _COMPOSITIONS and row.get("art_review")}
        self.open, self.closed, self.hashes = {}, {}, {}
        if isinstance(previous, dict) and previous.get("review_key") == self.key:
            for item in _records(previous, "findings"):
                self._add(item)
            for row in _records(previous, "resolutions"):
                if item := self._item(row.get("finding")):
                    # Reassembling the original plan may bring back a previously replaced shot.
                    if (row.get("verdict") == "fixed" and item.get("proof")
                            and self._proof(item) == item["proof"]):
                        self.open[item["id"]] = item
                    else:
                        self.closed[item["id"]] = row
        for issue in _records(plan, "issues"):
            if issue.get("code") == "PROGRAM_REVIEW":
                self._art_issue({"line": issue.get("line"), "kind": "picture", "code": "PROGRAM_REVIEW",
                                 "problem": issue.get("detail") or "程序动画的画面仍需复核。"})
        for lid, (method, note) in self.overlays.items():
            self._art_issue({"line": lid, "kind": "picture", "code": "OVERLAY_REVIEW",
                             "overlay_method": method, "problem": note})

    def _art_issue(self, row):
        if item := self._item(row):
            prior = self.closed.get(item["id"])
            if not prior or not prior.get("proof") or prior["proof"] != self._proof(item):
                self._add(item)

    def _item(self, row) -> dict | None:
        if not isinstance(row, dict):
            return None
        lid, kind, problem = row.get("line"), row.get("kind"), row.get("problem")
        if (not isinstance(lid, str) or lid not in self.tasks or kind not in ("picture", "text")
                or not isinstance(problem, str) or not problem.strip() or row.get("task", self.tasks[lid]) != self.tasks[lid]):
            return None
        problem = problem.strip()[:320]
        item = {"id": _digest([lid, kind, problem])[:16], "line": lid, "kind": kind, "problem": problem,
                "task": self.tasks[lid], "proof": row.get("proof") if isinstance(row.get("proof"), dict) else {}}
        if row.get("code") == "PROGRAM_REVIEW":
            if lid not in self.programs:
                return None
            item["code"] = "PROGRAM_REVIEW"
        elif row.get("code") == "OVERLAY_REVIEW":
            if self.overlays.get(lid) != (row.get("overlay_method"), problem):
                return None
            item.update(code="OVERLAY_REVIEW", overlay_method=row["overlay_method"])
        return item

    def _proof(self, item):
        return _shot_proof(self.ctx, item["line"], item["kind"], self.hashes)

    def _add(self, row):
        if item := self._item(row):
            # Old summaries lack frame hashes. Establish the baseline at this first render.
            item["proof"] = item["proof"] or self._proof(item)
            self.open.setdefault(item["id"], item)
            self.closed.pop(item["id"], None)

    def _in_scope(self, lid):
        return self.scope is None or lid in self.scope

    def prompt(self) -> str:
        rows = [{k: row[k] for k in ("id", "line", "kind", "problem")}
                for row in self.open.values() if self._in_scope(row["line"])]
        if not rows:
            return ""
        return ("待复核项（旧秒数只作参考，请按本版镜号重新定位）。逐条核对，未解决的保留。"
                "在 finish.resolutions 按 id 报告已排除的问题，evidence 描述实际看见什么，at_s 用本镜终版抽帧标注的秒数。"
                "仅当本镜对应画面或字幕确有变化才可填 verdict=fixed。若原判断有误，先用 inspect_action 查看本镜，"
                "再用 verdict=false_positive 引用密集抽帧的具体秒数，说明反证，不要声称修改过。\n"
                + json.dumps(rows, ensure_ascii=False) + "\n")

    def _resolve(self, reply):
        if not isinstance(reply, dict) or not isinstance(reply.get("id"), str):
            return
        item = self.open.get(reply["id"])
        if not item or not self._in_scope(item["line"]):
            return
        at, verdict, evidence = reply.get("at_s"), reply.get("verdict"), reply.get("evidence")
        if (type(at) not in (float, int) or not 0 <= at < math.inf or verdict not in ("fixed", "false_positive")
                or not isinstance(evidence, str) or len(evidence.strip()) < 6):
            return
        lid = item["line"]
        clip = next((c for _, c in self.ctx.timeline.video_clips() if c.id == f"c_{lid}"), None)
        if not clip or not ticks_to_sec(clip.tl_start) <= at < ticks_to_sec(clip.tl_start + clip.tl_dur):
            return
        render = self.ctx.last_render
        dense = at in render.get("seen_action_times", ())
        proof = self._proof(item)
        if verdict == "fixed":
            if not dense and not any(round(t, 2) == at for t, _ in render["shot_frames"].get(lid, [])):
                return
            if not all(proof.get(k) and item["proof"].get(k) and proof[k] != item["proof"][k]
                       for k in ("input", "frames")):
                return
        elif not dense:
            return
        self.closed[item["id"]] = {"finding": self.open.pop(item["id"]), "verdict": verdict, "at_s": at,
                                   "evidence": evidence.strip()[:320], "proof": proof,
                                   "version": self.ctx.timeline.version}

    def finish(self, result, verified: bool, flagged: dict | None = None) -> dict:
        replaced = {c.id.removeprefix("c_") for _, c in result.timeline.video_clips()
                    if c.asset_id != "s_" + c.id.removeprefix("c_")}
        self.open = {key: item for key, item in self.open.items()
                     if item.get("code") not in ("PROGRAM_REVIEW", "OVERLAY_REVIEW") or item["line"] not in replaced}
        carried = set(self.open)
        rejected = False
        if verified:
            args = self.ctx.events[-1].get("args") or {}
            for reply in _records(args, "resolutions"):
                self._resolve(reply)
                rejected |= isinstance(reply.get("id"), str) and reply["id"] in self.open
            rows = _records(args, "findings")
            if not rows and args.get("status") == "needs_review" and isinstance(result.summary, str):
                known = {item["line"] for item in self.open.values()}
                rows = [row for row in _legacy_findings(result.summary, result.timeline) if row["line"] not in known]
            for row in rows:
                if isinstance(row.get("line"), str) and self._in_scope(row["line"]):
                    self._add({k: row.get(k) for k in ("line", "kind", "problem")})
            if flagged:
                for _, clip in result.timeline.video_clips():
                    if clip.id in flagged and flagged[clip.id] == clip.asset_id:
                        self._add({"line": clip.id.removeprefix("c_"), "kind": "picture",
                                   "problem": "请确认动作能否看清。保留了当前画面，没有用额外的文字说明动作结果。"})
        reversals = [row for key, row in self.closed.items()
                     if key in carried and key not in self.open and row.get("verdict") == "false_positive"]
        if reversals or (self.open and (result.status == "done" or rejected)):
            numbers = {c.id.removeprefix("c_"): i for i, c in enumerate(
                sorted((c for _, c in result.timeline.video_clips()), key=lambda c: c.tl_start), 1)}
            # Don't repeat a purported repair when the evidence only supports
            # withdrawing an observation, or when an open finding contradicts it.
            notes = [f"复看第 {numbers[row['finding']['line']]} 镜（{row['at_s']} 秒）后撤回原判断。"
                     f"{row['evidence'].rstrip('。')}。" for row in reversals]
            if self.open:
                result.status = "needs_review"
                notes.append("以下画面仍需复核。")
                notes.extend(f"第 {numbers[row['line']]} 镜，{row['problem'].rstrip('。')}。"
                             for row in list(self.open.values())[:4] if row["line"] in numbers)
            result.summary = "".join(notes)
        return {"review_key": self.key, "findings": list(self.open.values()), "resolutions": list(self.closed.values())}


@dataclass
class ReviewResult:
    status: str
    timeline: Timeline
    assets: dict[str, AssetMeta]
    summary: str
    questions: list[Question] = field(default_factory=list)
    resourced: list[dict] = field(default_factory=list)
    turns: int = 0
    ops_calls: int = 0
    review_state: dict = field(default_factory=dict)


class ReviewEditor(Editor):
    """Editor whose first message and every render carry the frames as images."""

    def __init__(self, *args, first_message: list[dict], **kwargs):
        super().__init__(*args, **kwargs)
        self.first_message = first_message
        self.pending_view = (self.ctx.last_render, first_message, 1)
        self.action_view = None
        self.collecting_actions = False
        self.history = []
        self.actions = []
        self.recap = []
        self.overview = None
        self.image_labels = []
        self.turn_notes = []

    def initial_messages(self) -> list[dict]:
        return [{"role": "user", "content": self.first_message}]

    def _progress(self) -> str:
        """Describe cumulative coverage even when earlier image messages are dropped."""
        turn = len(self.turn_notes) + 1
        hint = f"本轮审片进度（第 {turn}/{self.max_turns} 轮）。"
        render = self.ctx.last_render
        if not render:
            return hint + ("修改后未能重新核实画面，调用 finish 并标 needs_review。" if turn == self.max_turns else
                           "时间线已改动，请用 render_proxy 复核修改后的画面。")
        total = len(render.get("frame_pages") or [])
        if not total:
            return hint + "当前版本未能抽帧，不应声称已看过。"
        missing = _unseen(render)
        hint += f"当前版本 v{render['version']} 已累计提供 {total - len(missing)}/{total} 页抽帧。"
        if turn == self.max_turns:
            return hint + "本轮只调用 finish，未看全或仍有问题时用 needs_review。"
        if missing:
            return hint + f"把本批问题记在 notes，下一批用 inspect_frames(page={missing[0]})。"
        hint += "全部页已提供，结合各批记录修正已核实的问题，无需修改就结束。"
        # One call to request the new render, then one request per
        # batch, with finish in the last request.
        batches = math.ceil(total / PAGES_PER_VIEW)
        remaining = self.max_turns - turn
        if remaining == batches:
            hint += "若有必要修正，本轮修改后紧接着调用 render_proxy，才能留够复核时间。"
        elif remaining < batches:
            hint += "剩余轮次不够全片复核新版本，有疑点要在结论里说明。"
        else:
            hint += f"改完请预留 {batches + 1} 轮重新渲染、复核和提交结论。"
        return hint

    def view(self, messages: list[dict]) -> list[dict]:
        """Send the current batch, one bounded recap and, when short, the shot overview."""
        action_tool = self.registry.get("inspect_action")
        if action_tool:
            action_tool.remaining = ACTION_LIMIT
        current = self.ctx.last_render
        if self.overview and self.overview[0] is not current:
            self.overview = None
        if self.action_view and self.action_view[0] is not current:
            self.action_view = None
            self.history, self.actions, self.recap = [], [], []
        if self.collecting_actions and self.action_view:
            out = self.ctx.workdir / f"action_recap_v{current['version']}_{len(self.ctx.events)}.jpg"
            try:
                self.recap = _action_recap(self.history, self.actions, out)
            except (OSError, ValueError):
                self.recap = [{"type": "text", "text": "动作回看图不可用，请按实际收到的抽帧核对。"}]
        # Never append a later turn's action sheets to a message already sent.
        self.collecting_actions = False
        last = max((i for i, m in enumerate(messages) if _has_image(m)), default=-1)
        # A render or inspection can be followed by finish in the same
        # turn. Count pages only when sent in a subsequent model request.
        render, parts, start = self.pending_view
        if last >= 0 and render and render is current and messages[last]["content"] is parts:
            stop = min(start + PAGES_PER_VIEW, len(render["frame_pages"]) + 1)
            render["seen_pages"] = sorted(set(render["seen_pages"]).union(range(start, stop)))
            if start == 1 and len(render["frame_pages"]) <= PAGES_PER_VIEW:
                # A short portrait cut can span several pages. Keep exactly
                # the overview pairs, excluding brief and appended action sheets.
                offset = int(parts is self.first_message)
                self.overview = (render, parts[offset:offset + 2 * (stop - start)])
        if (last >= 0 and current and self.action_view and self.action_view[0] is current
                and messages[last]["content"] is parts):
            # A tool request, even at this version number, isn't a viewed image.
            current.setdefault("seen_action_times", set()).update(
                t for batch in self.actions for t in batch["times_s"])
        out = []
        for i, m in enumerate(messages):
            if _has_image(m):
                if i != last or not current or m["content"] is not parts:
                    # The first item contains the brief and task. All later image
                    # messages are labels only. The tool replies keep exact times.
                    if i:
                        continue
                    m = {**m, "content": self.first_message[:1]}
                elif self.action_view:
                    # Only repeat pages that were already sent. A recap or a
                    # local inspection must never satisfy the page coverage gate.
                    overview = self.overview[1] if render is None and self.overview else []
                    m = {**m, "content": overview + self.recap + parts}
            out.append(m)
        # Replace the progress note on each request. Never let a stale
        # "next page" instruction survive the page or the render it referred to.
        progress = self._progress()
        self.turn_notes.append(progress)
        head, *rest = out[0]["content"]
        out[0] = {**out[0], "content": [{**head, "text": head["text"] + "\n\n" + progress}, *rest]}
        # The complete history in the trace differs from the images actually
        # attached to each model request. Keep their labels without image data.
        self.image_labels.append([label["text"] for m in out if _has_image(m)
                                  for label, pic in zip(m["content"], m["content"][1:])
                                  if pic.get("type") == "image_url" and "text" in label])
        return out

    def after_tool(self, name: str, result: ToolResult) -> list[dict]:
        if name == "inspect_action" and result.ok:
            meta = result.meta
            parts = [{"type": "text", "text": f"v{meta['version']} 成片 {meta['at_s']} 秒附近的动作抽帧，不能替代逐镜审片。"},
                     image_part(meta["action_sheet"], max_side=1536)]
            # The model can issue several inspections in one turn. Send them
            # as one labelled message or view() would drop all but the last.
            if self.collecting_actions and self.action_view and self.action_view[0] is self.ctx.last_render:
                self.actions.append(meta)
                self.action_view[1].extend(parts)
                if self.pending_view[0] is not None:  # inspect_frames in between copied the details
                    self.pending_view[1].extend(parts)
                return []
            self.collecting_actions = True
            self.history.extend(self.actions)
            self.actions = [meta]
            self.pending_view = (None, parts, 1)
            self.action_view = (self.ctx.last_render, parts)
            return [{"role": "user", "content": parts}]
        if name not in ("render_proxy", "inspect_frames") or not result.ok:
            return []
        parts = _page_parts(result.meta)
        # A reviewer often returns to the page to place the movement in context.
        # Keep the latest batch alongside it, never across a new render.
        if self.action_view and self.action_view[0] is self.ctx.last_render:
            parts.extend(self.action_view[1])
        else:
            self.action_view = None
            self.history, self.actions, self.recap = [], [], []
        self.pending_view = (self.ctx.last_render, parts, result.meta.get("page", 1))
        return [{"role": "user", "content": parts}]


def _unverified_replacement(before: Timeline, after: Timeline, automatic: bool) -> bool:
    """Only preserve an unreviewed take if its sole purpose was to fill an existing gap."""
    old = {c.id: c for _, c in before.video_clips()}
    new = {c.id: c for _, c in after.video_clips()}
    if old.keys() != new.keys():
        return True
    changes = [c for c in old.values() if new[c.id].asset_id != c.asset_id]
    if not changes:
        return automatic
    for c in changes:
        end = min((other.tl_start for other in old.values() if other.tl_start > c.tl_start),
                  default=before.duration_ticks)
        if c.tl_start + c.tl_dur >= end or new[c.id].tl_start + new[c.id].tl_dur < end:
            return True
    return False


def review(llm: LLM, plan: dict, sourcing: dict, timeline: Timeline, assets: dict[str, AssetMeta],
           renderer, workdir: Path, fill_line=None, max_turns: int = 6, max_usd: float = 0.5,
           qc_fn=run_qc, task: str | None = None, scope: set[str] | None = None,
           brief: dict | None = None, pending_questions: list[Question] | None = None,
           previous_review: dict | None = None) -> ReviewResult:
    """Render, look, fix. Returns the reviewed timeline (the input is not modified).

    task: the user's feedback (va revise). With a task the Editor does what the user asked
    instead of its own review, and `scope` limits edits to the lines they named."""
    workdir.mkdir(parents=True, exist_ok=True)
    store = TimelineStore(timeline, dict(assets))
    ctx = ToolContext(store=store, project_id=timeline.project_id, workdir=workdir, renderer=renderer, qc_fn=qc_fn)
    render = ReviewRenderTool(plan, sourcing)
    first = render.run(ctx, {"reason": "first look"})
    rows = _script_rows(plan, sourcing, ctx)
    findings = _ReviewFindings(ctx, plan, sourcing, rows, previous_review, scope)
    if not first.ok:
        skipped = ReviewResult("skipped", timeline, assets, f"review skipped: {first.error}")
        skipped.review_state = findings.finish(skipped, False)
        return skipped
    asker = NoteQuestionTool(pending_questions)
    from va.agent.tools import ApplyOpsTool, GetQcTool, GetTimelineTool

    scoped = _scope_check(timeline, scope) if scope is not None else None
    from va.skills import _clauses

    approved = "\n".join(text for k, f in (brief or {}).items()
                         if isinstance(f, dict) and f.get("locked") and k != "avoid"
                         for text, declined in _clauses(f.get("value")) if not declined)
    fixed_camera = bool(re.search(r"固定(?:镜头|机位|构图)|锁定(?:镜头|机位)|不推拉|不运镜|fixed camera",
                                  approved, re.IGNORECASE))
    flagged = {}

    def check(before, after):
        if scoped and (reason := scoped(before, after)):
            return reason
        if reason := asker.check(before, after):
            return reason
        return _review_guard(before, after, plan, ctx.assets, approved_copy=None if task else approved,
                             flagged=flagged)

    tools: list[BaseTool] = [GetTimelineTool(), ApplyOpsTool(check), UndoTool(asker), render, InspectFramesTool(), InspectActionTool(),
                             GetQcTool(), asker, ReviewFinishTool()]
    if fill_line is not None:
        tools.insert(2, ResourceLineTool(plan, fill_line, workdir / "resourced", scope=scope,
                                         sourcing=sourcing, questions=asker, automatic=not task,
                                         fixed_camera=fixed_camera))
    from va.sourcing import motion, search

    sources = "本轮未开放 resource_line。需要换画面时，在 summary 中给出镜号和补镜建议。\n"
    if fill_line is not None:
        from va.sourcing.execute import AIBudget

        available = ["内置动画与排版"]
        if any((a := ctx.assets.get(c.asset_id)) and a.generator == "ai_video" and a.label == "AI 生成" and not a.rights
               for _, c in ctx.timeline.video_clips()):
            available.append("frame_still（已标注 AI 视频的局部取帧或满幅题字）")
        if not plan.get("local_visuals"):
            if not plan.get("no_stock"):
                available.extend(("retrieve_image", "retrieve_video"))
            slots = [ticks_to_sec(ResourceLineTool._slot(ctx, c.id, c)) for _, c in ctx.timeline.video_clips()
                     if scope is None or c.id.removeprefix("c_") in scope]
            if slots and not asker.pending:
                available.extend(k for k in _affordable(fill_line, min(slots)) if k not in (plan.get("excluded_generation") or []))
        sources = "本轮 resource_line 可尝试" + "、".join(available) + "。其余来源不调用。\n"
        sources += "只有列出的生成来源可以在剩余预算内尝试，未列出的不要建议重新生成。\n"
        bound = getattr(fill_line, "keywords", None) or {}
        budget = getattr(bound.get("minimax"), "budget", None)
        if isinstance(budget, AIBudget) and {"ai_image", "ai_video"}.intersection(available):
            sources += (f"审片开始时生成画面预算剩余约 {budget.limit - budget.spent:g} {budget.unit}。"
                        f"{budget.pricing_note()}这些是内部估价，不向观众显示。\n")
        sources += "可用项目图片 id 为 " + json.dumps(sorted(_project_images(fill_line, ctx)), ensure_ascii=False) + "。\n"
        if "retrieve_video" in available and (down := search.unreachable()):
            sources += f"本次连不上的图库有 {', '.join(down)}。避免反复重试，缺镜头时说明需要补拍的动作。\n"
    from va.agent.planner import review_reading_runs

    if asker.pending:
        unanswered = [{"question": q.text, "affects": q.affects or [q.subject]} for q in asker.pending]
        sources += ("这些决定仍在等待用户回答。保留涉及的片段，不要重复提问或把本轮其他反馈视作同意。\n"
                    + json.dumps(unanswered, ensure_ascii=False) + "\n")

    for row in rows:
        if row.get("overlay_method") in _COMPOSITIONS:
            # The scoped findings below already include outstanding notes.
            # Never repeat a dismissed observation as a new warning.
            row.pop("art_review", None)
    if findings.programs:
        sources += ("program_animation 是程序绘制的动画，没有可编辑图层。可照常剪辑，"
                    "除非用户明确要求换镜，否则保留画面并把需要重绘的问题记入 findings。\n")
    sources += findings.prompt()
    editable = fill_line is not None and any(row.get("editable_art") for row in rows)
    if editable:
        from va.agent.illustration import BINDING_GUIDE

        sources += _ART_EDIT + BINDING_GUIDE
        if any(row.get("editable_art", {}).get("outlines") for row in rows):
            sources += _OUTLINE_EDIT
        if fixed_camera:
            sources += "本次机位已锁定，adjust_illustration 不接受 camera。\n"
    else:
        for row in rows:
            row.pop("editable_art", None)
    script = json.dumps(rows, ensure_ascii=False, indent=None if editable else 1)
    content = [
        {"type": "text", "text": (
            sources
            + ("只允许现有素材和本地动画，不得新增外部画面。\n" if plan.get("local_visuals") else "")
            + (f"Brief（locked=用户已确认；画面做法、时长、旁白都按这个来）：\n{json.dumps(brief, ensure_ascii=False)}\n\n"
               if brief else "")
            + _story_context(plan)
            + (_watchpoints(plan) + review_reading_runs(rows, brief) if not task and scope is None else "")
            + f"脚本与剪辑意图。caption 是原稿，current_caption 是本轮开始时的字幕。重渲染后以 changed_shots、最新时间线和帧图为准。\n{script}\n\n"
            f"时间线：\n{timeline_digest(ctx.timeline)}\n\n"
            f"QC：{json.dumps(first.meta['qc'], ensure_ascii=False)}\n\n"
            + (f"本轮仅可改动 {sorted(scope)} 内的内容。不要改整条轨或其他行引用的插镜来源。\n\n"
               if scope is not None else "")
            + (f"用户看过这一版，反馈如下。这一轮只做用户要的修改，别的行不要动；"
               f"做不到的（比如改旁白的词，需要重新配音）在 finish 里写清楚：\n{task}\n\n" if task else "")
            + "每行从左到右依次为同一镜头不同时刻的抽帧。主镜、插入和返回画面分别占一行。"
            + ("先找到用户说的那几行，再动手。" if task else "先看相邻镜头有没有推进，再逐行核对画面与台词。"))},
    ]
    content.extend(_page_parts(first.meta))
    from va.skills import SEQUENCE, guidance, review_skills

    active = {c.id.removeprefix("c_"): ctx.assets[c.asset_id].generator for _, c in ctx.timeline.video_clips()
              if c.asset_id in ctx.assets and (ctx.assets[c.asset_id].generator or c.asset_id.startswith("r_"))}
    selected = [SEQUENCE, *review_skills(plan, sourcing, active)]
    system = (REVIEW_SYSTEM.replace("{action_limit}", str(ACTION_LIMIT)).replace("{templates}", motion.catalog())
              + guidance(selected, "验收"))
    if plan.get("no_stock"):
        system += "\n本片禁止图库检索。"
    if plan.get("excluded_generation"):
        system += "\n本片禁用以下生成来源 " + ", ".join(plan["excluded_generation"])
    editor = ReviewEditor(_QuestionsFirst(llm), store, ctx, registry=ReviewTools(tools, ctx), max_turns=max_turns, max_usd=max_usd,
                          system=system, first_message=content)
    result = editor.run()
    latest = ctx.last_render or {}
    count = len(latest.get("frame_pages") or [])
    if result.status == "done" and latest.get("version") != result.timeline.version:
        result.status = "needs_review"
        result.summary += f" 终版 v{result.timeline.version} 尚未重新渲染和查看，需复核。"
    elif result.status == "done" and (not count or len(latest["seen_pages"]) < count):
        result.status = "needs_review"
        result.summary += " 尚有画面未抽帧或未查看，需复核。"
    if asker.pending and result.status == "done":
        result.status = "needs_review"
        result.summary = (result.summary + " 请先回答「待确认」中的问题，再继续修改相关片段。").strip()
    if asker.incomplete and result.status == "done":
        result.status = "needs_review"
        result.summary = "审片问题没有生成完整，已暂停修改。请检查当前预览。"
    # An unfinished review is not approval to overwrite a usable cut. The
    # event log still records attempts, including any paid takes and undos.
    verified = (latest.get("version") == result.timeline.version and count and not _unseen(latest)
                and result.status in ("done", "needs_review")
                and any(e.get("tool") == "finish" and e.get("ok") for e in ctx.events))
    if (not verified and result.timeline.version != timeline.version
            and _unverified_replacement(timeline, result.timeline, not task and scope is None)):
        ctx.events.append({"tool": "rollback", "from": result.timeline.version, "to": timeline.version})
        result.timeline = timeline.model_copy(deep=True)
        result.summary = "这次修改没能完成复核，已保留审片前的版本。请检查预览。"
    elif result.status == "budget_exhausted" and result.timeline.version == timeline.version:
        result.summary = "审片尚未完成，保留了原来的版本。请检查预览。"
    state = findings.finish(result, verified, flagged)
    adopted = {c.asset_id for _, c in result.timeline.all_clips()}
    resourced = [{k: v for k, v in e.items() if k != "editable_art"}
                 for e in ctx.events if e.get("tool") == "resource_line" and e.get("line")
                 and e.get("asset_id") in adopted]
    kept = {key: meta for key, meta in ctx.assets.items() if key in assets or key in adopted}
    (workdir / "review_trace.json").write_text(json.dumps({
        "status": result.status, "turns": result.turns, "ops_calls": result.ops_calls, "summary": result.summary,
        **state,
        "image_labels": editor.image_labels, "turn_notes": editor.turn_notes,
        "skills_used": selected, "events": ctx.events, "messages": _strip_images(result.messages)}, ensure_ascii=False, indent=2), encoding="utf-8")
    return ReviewResult(result.status, result.timeline, kept, result.summary, asker.questions, resourced,
                        result.turns, result.ops_calls, state)


def _has_image(message: dict) -> bool:
    content = message.get("content")
    return isinstance(content, list) and any(p.get("type") == "image_url" for p in content)


def _strip_images(messages: list[dict]) -> list[dict]:
    """Base64 frames make the trace unreadable; keep a placeholder."""
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            content = [p if p.get("type") != "image_url" else {"type": "image_url", "image_url": "<frames>"} for p in content]
        out.append({**m, "content": content})
    return out
