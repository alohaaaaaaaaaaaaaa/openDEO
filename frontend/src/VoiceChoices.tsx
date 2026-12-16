import { useId, useState } from "react";
import {
  Check,
  ChevronDown,
  CirclePlay,
  CircleStop,
  Search,
} from "lucide-react";
import { useVoicePreview } from "./useVoicePreview";
import { voiceGroups, voices } from "./voices";
import "./voices.css";

type Choice = {
  id: string;
  name: string;
  group?: string;
  clip?: string;
  gainDb?: number;
};
type Props = {
  voice: string;
  savedVoice: string;
  set: (id: string) => void;
  saving?: boolean;
};

export function VoiceChoices({
  voice,
  savedVoice,
  set,
  saving = false,
}: Props) {
  const group = useId();
  const [filter, setFilter] = useState("全部");
  const [search, setSearch] = useState("");
  const preview = useVoicePreview(saving);
  const all = filter === "全部";
  const samples = all ? voices : voices.filter((v) => v.group === filter);
  const choices: Choice[] = [];
  if (all) {
    choices.push({ id: "", name: "自动选择" });
    if (savedVoice && !voices.some((v) => v.id === savedVoice))
      choices.push({ id: savedVoice, name: "自定义声音" });
  }
  choices.push(...samples);
  const keyword = search.trim();
  const results = choices.filter(
    (v) => v.name.includes(keyword) || v.group?.includes(keyword),
  );

  return (
    <div className="voice-picker">
      <div className="voice-search">
        <Search aria-hidden="true" />
        <input
          type="search"
          aria-label="搜索声音"
          placeholder={`搜索 ${samples.length} 种声音`}
          value={search}
          onChange={(event) => {
            preview.stop();
            setSearch(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing)
              event.preventDefault();
          }}
        />
        <div className="voice-filter">
          <select
            aria-label="声音分类"
            value={filter}
            onChange={(event) => {
              preview.stop();
              setFilter(event.target.value);
            }}
          >
            {voiceGroups.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
          <ChevronDown aria-hidden="true" />
        </div>
      </div>
      <div
        key={filter + ":" + keyword}
        className="opset-list voice-list"
        role="radiogroup"
        aria-label="旁白声音"
      >
        {results.map(({ id, name, group: category, clip, gainDb }) => {
          const playing = preview.playing === clip;
          const action = (playing ? "停止试听" : "试听") + name;
          return (
            <div key={id} className="voice-row">
              <label className="voice-choice">
                <input
                  type="radio"
                  name={group}
                  checked={voice === id}
                  aria-label={name}
                  onChange={() => {
                    if (!playing) preview.stop();
                    set(id);
                  }}
                />
                <span>{name}</span>
                {category === "粤语" && all && <small>粤语</small>}
                {voice === id && <Check aria-hidden="true" />}
              </label>
              {clip && (
                <button
                  type="button"
                  className="voice-play"
                  aria-label={action}
                  title={action}
                  onClick={() => preview.toggle(clip, gainDb ?? 0)}
                >
                  {playing ? <CircleStop /> : <CirclePlay />}
                </button>
              )}
            </div>
          );
        })}
        {!results.length && (
          <p className="voice-empty" role="status">
            没有找到匹配的声音
          </p>
        )}
      </div>
      {preview.error && <p role="alert">这段试听暂时无法播放，请再试一次。</p>}
    </div>
  );
}
