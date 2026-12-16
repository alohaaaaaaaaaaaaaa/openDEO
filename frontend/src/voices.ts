export const voiceGroups = ["全部", "女声", "男声", "童声", "粤语"] as const;
type Group = Exclude<(typeof voiceGroups)[number], "全部">;

// Original speech-2.8-turbo samples. Match playback to -21.5 LUFS, with
// 1.5 dB of true-peak headroom, without re-encoding the signed MP3s.
function sample(
  id: string,
  clip: string,
  name: string,
  group: Group,
  gainDb: number,
) {
  return { id, clip, name, group, gainDb };
}

export const voices = [
  sample("female-chengshu", "mature", "成熟女声", "女声", 3.8),
  sample("Chinese (Mandarin)_Gentleman", "gentleman", "温润男声", "男声", 4.2),
  sample("Chinese (Mandarin)_Warm_Bestie", "warm", "温暖闺蜜", "女声", 11.9),
  sample("male-qn-jingying", "steady", "沉稳男声", "男声", 3.8),
  sample("female-tianmei", "sweet", "甜美女声", "女声", 2.2),
  sample("male-qn-qingse", "fresh", "清新男声", "男声", 0.9),
  sample("female-shaonv", "girl", "少女音", "女声", 3.2),
  sample("Chinese (Mandarin)_Radio_Host", "radio", "电台男主播", "男声", 2.8),
  sample("Chinese (Mandarin)_News_Anchor", "anchor", "新闻女声", "女声", -0.4),
  sample(
    "Chinese (Mandarin)_Male_Announcer",
    "announcer",
    "播报男声",
    "男声",
    4.2,
  ),
  sample("Chinese (Mandarin)_Wise_Women", "wise", "阅历姐姐", "女声", 2.9),
  sample(
    "Chinese (Mandarin)_Lyrical_Voice",
    "lyrical",
    "抒情男声",
    "男声",
    -1.2,
  ),
  sample("Chinese (Mandarin)_Gentle_Senior", "senior", "温柔学姐", "女声", 0.9),
  sample(
    "Chinese (Mandarin)_Sincere_Adult",
    "sincere",
    "真诚青年",
    "男声",
    9.6,
  ),
  sample(
    "Chinese (Mandarin)_Kind-hearted_Elder",
    "grandma",
    "花甲奶奶",
    "女声",
    4.0,
  ),
  sample("Chinese (Mandarin)_Humorous_Elder", "elder", "搞笑大爷", "男声", 0.5),
  sample(
    "Chinese (Mandarin)_Kind-hearted_Antie",
    "aunt",
    "热心大婶",
    "女声",
    0.5,
  ),
  sample("Chinese (Mandarin)_Crisp_Girl", "crisp", "清脆少女", "女声", 9.0),
  sample("female-yujie", "confident", "御姐音", "女声", 3.6),
  sample("Chinese (Mandarin)_Warm_Girl", "bright", "温暖少女", "女声", 2.2),
  sample("Chinese (Mandarin)_Sweet_Lady", "gentle", "温柔甜声", "女声", 3.6),
  sample("Chinese (Mandarin)_Soft_Girl", "soft", "软软女孩", "女声", 5.0),
  sample(
    "Chinese (Mandarin)_Southern_Young_Man",
    "southern",
    "南方小哥",
    "男声",
    8.3,
  ),
  sample("Chinese (Mandarin)_Gentle_Youth", "youth", "温润青年", "男声", 12.4),
  sample(
    "Chinese (Mandarin)_Reliable_Executive",
    "executive",
    "沉稳高管",
    "男声",
    0.4,
  ),
  sample("male-qn-daxuesheng", "college", "青年大学生", "男声", 2.2),
  sample(
    "Chinese (Mandarin)_Unrestrained_Young_Man",
    "casual",
    "不羁青年",
    "男声",
    8.6,
  ),
  sample("male-qn-badao", "strong", "霸道青年", "男声", 4.3),
  sample(
    "Chinese (Mandarin)_Stubborn_Friend",
    "friend",
    "嘴硬竹马",
    "男声",
    3.5,
  ),
  sample(
    "Chinese (Mandarin)_HK_Flight_Attendant",
    "flight",
    "港普空姐",
    "女声",
    3.6,
  ),
  sample("Robot_Armor", "robot", "机械战甲", "男声", -0.2),
  sample("Chinese (Mandarin)_Mature_Woman", "elegant", "傲娇御姐", "女声", 3.4),
  sample("Arrogant_Miss", "proud", "嚣张小姐", "女声", 4.5),
  sample("clever_boy", "clever", "聪明男童", "童声", 4.2),
  sample("lovely_girl", "lovely", "萌萌女童", "童声", 5.7),
  sample("cute_boy", "cute", "可爱男童", "童声", 5.4),
  sample(
    "Chinese (Mandarin)_Straightforward_Boy",
    "frank",
    "率真弟弟",
    "童声",
    2.6,
  ),
  sample(
    "Chinese (Mandarin)_Pure-hearted_Boy",
    "pure",
    "清澈少年",
    "童声",
    2.7,
  ),
  sample("Chinese (Mandarin)_Cute_Spirit", "spirit", "憨憨萌兽", "童声", 1.4),
  sample(
    "Cantonese_ProfessionalHost（F)",
    "yue-host-f",
    "专业女主持",
    "粤语",
    0.6,
  ),
  sample(
    "Cantonese_ProfessionalHost（M)",
    "yue-host-m",
    "专业男主持",
    "粤语",
    -0.1,
  ),
  sample("Cantonese_GentleLady", "yue-gentle", "温柔女声", "粤语", 1.1),
  sample("Cantonese_PlayfulMan", "yue-lively", "活泼男声", "粤语", 2.9),
  sample("Cantonese_KindWoman", "yue-kind", "善良女声", "粤语", -2.2),
  sample("Cantonese_CuteGirl", "yue-sweet", "可爱女孩", "粤语", 1.7),
];

export function voiceLabel(id: string) {
  if (!id) return "自动选择";
  const voice = voices.find((v) => v.id === id);
  if (!voice) return "自定义声音";
  return voice.group === "粤语" ? voice.name + "（粤语）" : voice.name;
}
