export type StudioTab = "create" | "yolo" | "plan" | "run" | "gallery" | "settings"

export type ReferenceMode = "prompt_only" | "local_upload" | "pinterest" | "ref_to_prompt"
export type ReverseMutationLevel = "lock" | "shift" | "wild"
export type ReversePromptEngine = "muse_cdp" | "vision_api" | "muse_only"
export type ReverseDnaField =
  | "era_medium_aesthetic"
  | "color_tone_optics"
  | "lighting_mood"
  | "framing_camera"
  | "subject_cast"
  | "pose_expression"
  | "outfit_and_scene"

export interface ReversePromptConfig {
  engine: ReversePromptEngine
  preset: string
  mix_variation_axes: boolean
  match_ref_orientation: boolean
  unique_ref_per_shot?: boolean
  auto_discover_refs?: boolean
  auto_discover_query?: string
  auto_discover_limit?: number
  auto_discover_curate?: boolean
  auto_discover_reuse_local?: boolean
  mutation_levels: Record<ReverseDnaField, ReverseMutationLevel>
  extra_instruction?: string
}

export interface ReversePromptPreset {
  id: string
  label: string
  description: string
  mutation_levels: Record<ReverseDnaField, ReverseMutationLevel>
}

export const REVERSE_DNA_FIELD_LABELS: Array<{ id: ReverseDnaField; label: string }> = [
  { id: "era_medium_aesthetic", label: "Era / Medium" },
  { id: "color_tone_optics", label: "Color / Optics" },
  { id: "lighting_mood", label: "Lighting / Mood" },
  { id: "framing_camera", label: "Framing / Camera" },
  { id: "subject_cast", label: "Subject / Cast" },
  { id: "pose_expression", label: "Pose / Expression" },
  { id: "outfit_and_scene", label: "Outfit & Scene" },
]

export const REVERSE_PROMPT_PRESETS_FALLBACK: ReversePromptPreset[] = [
  {
    id: "editorial_vibe_lock",
    label: "Editorial · Vibe Lock",
    description: "Khóa chặt chất ảnh/thập niên, màu/quang học, ánh sáng, bố cục & dáng; đổi mặt mẫu và biến nhẹ đồ/nền cùng tông sáng.",
    mutation_levels: {
      era_medium_aesthetic: "lock",
      color_tone_optics: "lock",
      lighting_mood: "lock",
      framing_camera: "lock",
      subject_cast: "shift",
      pose_expression: "lock",
      outfit_and_scene: "shift",
    },
  },
  {
    id: "pose_study_lock",
    label: "Pose Study · Lock Geometry",
    description: "Khóa chặt hình học tư thế, góc máy & chất quang học; đổi mạnh người mẫu và đổi nhẹ đồ/bối cảnh.",
    mutation_levels: {
      era_medium_aesthetic: "lock",
      color_tone_optics: "lock",
      lighting_mood: "shift",
      framing_camera: "lock",
      subject_cast: "wild",
      pose_expression: "lock",
      outfit_and_scene: "shift",
    },
  },
  {
    id: "headshot_commercial",
    label: "Headshot · Clean Commercial",
    description: "Khóa ánh sáng, framing & độ nét studio thương mại; thay người mẫu mới, biến nhẹ dáng mặt & trang phục công sở/nền sạch.",
    mutation_levels: {
      era_medium_aesthetic: "lock",
      color_tone_optics: "lock",
      lighting_mood: "lock",
      framing_camera: "lock",
      subject_cast: "wild",
      pose_expression: "shift",
      outfit_and_scene: "shift",
    },
  },
  {
    id: "full_scene_remix",
    label: "Full Scene Remix",
    description: "Giữ nguyên chất ảnh & đường cong màu của ref; đổi mạnh người mẫu, dáng và toàn bộ trang phục/bối cảnh.",
    mutation_levels: {
      era_medium_aesthetic: "lock",
      color_tone_optics: "lock",
      lighting_mood: "shift",
      framing_camera: "shift",
      subject_cast: "wild",
      pose_expression: "wild",
      outfit_and_scene: "wild",
    },
  },
]

const LEGACY_REVERSE_PRESET_MAP: Record<string, string> = {
  real_human_new_person: "editorial_vibe_lock",
  same_outfit_new_model: "editorial_vibe_lock",
  close_variation: "editorial_vibe_lock",
  full_scene_remix: "full_scene_remix",
}

const VALID_MUTATION_LEVELS: ReadonlyArray<ReverseMutationLevel> = ["lock", "shift", "wild"]
const VALID_REVERSE_ENGINES: ReadonlyArray<ReversePromptEngine> = [
  "muse_cdp",
  "vision_api",
  "muse_only",
]

export const DEFAULT_REVERSE_PROMPT_CONFIG: ReversePromptConfig = {
  engine: "muse_cdp",
  preset: "editorial_vibe_lock",
  mix_variation_axes: false,
  match_ref_orientation: true,
  unique_ref_per_shot: true,
  auto_discover_refs: false,
  auto_discover_query: "",
  auto_discover_limit: 0,
  auto_discover_curate: true,
  auto_discover_reuse_local: false,
  mutation_levels: { ...REVERSE_PROMPT_PRESETS_FALLBACK[0].mutation_levels },
  extra_instruction: "",
}

export function normalizeReversePromptConfig(
  raw?: Partial<ReversePromptConfig> | Record<string, unknown> | null
): ReversePromptConfig {
  const src = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>
  const engRaw = String(src.engine ?? DEFAULT_REVERSE_PROMPT_CONFIG.engine)
    .trim()
    .toLowerCase() as ReversePromptEngine
  const engine: ReversePromptEngine = VALID_REVERSE_ENGINES.includes(engRaw)
    ? engRaw
    : "muse_cdp"

  const rawPreset = String(src.preset ?? DEFAULT_REVERSE_PROMPT_CONFIG.preset).trim()
  const presetId = LEGACY_REVERSE_PRESET_MAP[rawPreset] || rawPreset
  const foundPreset = REVERSE_PROMPT_PRESETS_FALLBACK.find((p) => p.id === presetId)
  const mutationLevels: Record<ReverseDnaField, ReverseMutationLevel> = {
    ...(foundPreset
      ? foundPreset.mutation_levels
      : DEFAULT_REVERSE_PROMPT_CONFIG.mutation_levels),
  }

  const pickLevel = (val: unknown, fallback: ReverseMutationLevel): ReverseMutationLevel => {
    const low = String(val ?? "").trim().toLowerCase() as ReverseMutationLevel
    return VALID_MUTATION_LEVELS.includes(low) ? low : fallback
  }

  const rawLevels = src.mutation_levels
  if (rawLevels && typeof rawLevels === "object") {
    const lvlMap = rawLevels as Record<string, unknown>
    const hasV2Keys = REVERSE_DNA_FIELD_LABELS.some(
      (f) => f.id !== "pose_expression" && f.id in lvlMap
    )
    if (hasV2Keys) {
      for (const f of REVERSE_DNA_FIELD_LABELS) {
        if (f.id in lvlMap) {
          mutationLevels[f.id] = pickLevel(lvlMap[f.id], mutationLevels[f.id])
        }
      }
    } else {
      const cam = pickLevel(lvlMap.camera_realism, "lock")
      const lit = pickLevel(lvlMap.lighting_color, "lock")
      mutationLevels.era_medium_aesthetic = cam
      mutationLevels.framing_camera = cam
      mutationLevels.color_tone_optics = lit
      mutationLevels.lighting_mood = lit
      mutationLevels.subject_cast = pickLevel(lvlMap.person_identity, "shift")
      mutationLevels.pose_expression = pickLevel(lvlMap.pose_expression, "lock")
      const outfit = pickLevel(lvlMap.outfit_styling, "shift")
      const setting = pickLevel(lvlMap.setting_environment, "shift")
      const rank: Record<ReverseMutationLevel, number> = { lock: 0, shift: 1, wild: 2 }
      mutationLevels.outfit_and_scene = rank[outfit] >= rank[setting] ? outfit : setting
    }
  }

  return {
    engine,
    preset: foundPreset || presetId === "custom" ? presetId : "custom",
    mix_variation_axes: Boolean(src.mix_variation_axes ?? false),
    match_ref_orientation:
      typeof src.match_ref_orientation === "boolean" ? src.match_ref_orientation : true,
    unique_ref_per_shot:
      typeof src.unique_ref_per_shot === "boolean" ? src.unique_ref_per_shot : true,
    auto_discover_refs: Boolean(src.auto_discover_refs ?? false),
    auto_discover_query: String(src.auto_discover_query ?? "").replace(/\s+/g, " ").trim().slice(0, 260),
    auto_discover_limit: Math.max(0, Math.round(Number(src.auto_discover_limit ?? 0) || 0)),
    auto_discover_curate:
      typeof src.auto_discover_curate === "boolean" ? src.auto_discover_curate : true,
    auto_discover_reuse_local: Boolean(src.auto_discover_reuse_local ?? false),
    mutation_levels: mutationLevels,
    extra_instruction: String(src.extra_instruction ?? "").replace(/\s+/g, " ").trim().slice(0, 360),
  }
}
export type ReferenceStrengthMode =
  | "balanced"
  | "fashion_vibe"
  | "character_lock"
  | "layout_map"
  | "subject_keep"
  | "style_only"
export type CarrierOverrideMode = "auto" | "flat_2d" | "in_situ"
export type RealismMode = "real_world" | "studio_clean" | "creative_fantasy"
export type SubjectFocusMode =
  | "balanced"
  | "hero_spotlight"
  | "detail_flatlay"
  | "weighted_mix"

export interface SubjectFocusWeights {
  hero_spotlight: number
  balanced: number
  detail_flatlay: number
}

export type RunMode = "fixed" | "continuous"
export type MetadataExportMode = "csv" | "none"
export type IncludePromptPolicy = "auto_ai_prompts" | "always_off" | "always_on"

export function resolveDefaultIncludePromptCsv(
  category: string,
  policy: IncludePromptPolicy = "auto_ai_prompts",
  promptCategories?: string[]
): boolean {
  if (policy === "always_on") return true
  if (policy === "always_off") return false
  const catLow = (category || "").trim().toLowerCase()
  if (!catLow) return false
  const allowed = Array.isArray(promptCategories)
    ? promptCategories
    : ["AI Prompts"]
  return allowed.some((c) => (c || "").trim().toLowerCase() === catLow)
}

export function computeDhashSimilarityPct(
  hashA?: string | null,
  hashB?: string | null
): number | null {
  const a = (hashA || "").trim().toLowerCase()
  const b = (hashB || "").trim().toLowerCase()
  if (a.length !== 16 || b.length !== 16) return null
  if (!/^[0-9a-f]{16}$/.test(a) || !/^[0-9a-f]{16}$/.test(b)) return null
  let diffBits = 0
  for (let i = 0; i < 16; i++) {
    let xor = parseInt(a[i], 16) ^ parseInt(b[i], 16)
    while (xor > 0) {
      diffBits += xor & 1
      xor >>= 1
    }
  }
  return Math.round(((64 - diffBits) / 64) * 100)
}

export const REFERENCE_ADAPTIVE_PRESET_ID = "reference_adaptive"

export interface ReferenceModeProfile {
  id: ReferenceStrengthMode
  label: string
  badge: string
  description: string
  recommended_categories: string[]
  instruction_template: string
  custom_axis_label: string
  compositions: string[]
  lighting: string[]
  custom_axis: string[]
  is_customized?: boolean
}

export const CARRIER_OVERRIDE_OPTIONS: ReadonlyArray<{
  id: CarrierOverrideMode
  label: string
  shortLabel: string
  description: string
}> = [
  {
    id: "auto",
    label: "Auto (Theo từng ảnh mẫu)",
    shortLabel: "Auto carrier",
    description: "Ảnh mẫu trên giấy ra giấy, trên da/đời thực giữ trên da/đời thực",
  },
  {
    id: "flat_2d",
    label: "Ép phẳng 2D / Flash giấy",
    shortLabel: "Force 2D paper",
    description: "Tách họa tiết ra bản vẽ phẳng 2D trên giấy sạch dù ảnh mẫu chụp ngoài đời",
  },
  {
    id: "in_situ",
    label: "Ép thực tế / Trên da & vật thật",
    shortLabel: "Force real/skin",
    description: "Đưa thiết kế lên da thật, móng thật hoặc bối cảnh thật dù ảnh mẫu là bản vẽ 2D",
  },
]

export const REFERENCE_SAFE_AXES_DEFAULTS = {
  camera_angles: [
    "Maintain the exact viewing angle and framing scale of the reference image",
  ],
  compositions: [
    "Re-arranged primary motif silhouette with balanced asymmetrical flow",
    "Fresh central focal structure with clean breathing margins",
    "Redesigned secondary ornament placement and organic visual rhythm",
    "Shifted focal weight with varied element scale and spacing",
    "Diagonal motif movement with fresh contour and negative-space balance",
    "Restructured motif proportions and refined internal detail hierarchy",
  ],
  lighting: [
    "Consistent illumination and shading fidelity matching the reference surface",
    "Refined tonal contrast between crisp linework and soft midtone gradients",
    "Subtle highlight and shadow balance faithful to the reference medium",
    "Clean micro-detail clarity with natural, unforced tonal roll-off",
    "Delicate stipple, wash, or smooth shading depth matching the reference",
    "Crisp edge definition paired with soft transitional shading",
  ],
  atmospheres: [
    "Preserve the exact surface medium and background carrier of the reference image",
  ],
  custom_axis_label: "Motif redesign",
  custom_axis: [
    "Invent new primary shape contours, element count, and fine ornament details",
    "Replace the exact reference pattern with a fresh sibling design in the same craft",
    "Vary line weight, curvature, and decorative accents while keeping the same medium",
    "Create a distinct companion motif with new symmetry and focal sub-elements",
    "Redraw the core subject with fresh proportions, posture, and detail placement",
    "Introduce new structural branching and secondary micro-motifs in the same style",
  ],
} as const

export const REFERENCE_STRENGTH_OPTIONS: ReadonlyArray<{
  id: ReferenceStrengthMode
  label: string
  badge: string
  description: string
  recommendedCategories: string[]
}> = [
  {
    id: "balanced",
    label: "Motif & Surface",
    badge: "TATTOO · ART · NAIL",
    description:
      "Khóa chất liệu & bề mặt (giấy giữ giấy, da giữ da); thiết kế mới cấu trúc họa tiết không trùng 1:1",
    recommendedCategories: ["Tattoos", "Art", "Nail"],
  },
  {
    id: "fashion_vibe",
    label: "Fashion & Vibe Remix",
    badge: "OUTFITS · LOOKBOOK",
    description:
      "Khóa gu phối đồ, chất ảnh flash/mirror selfie/film; đổi gương mặt mẫu mới, mix lại trang phục & dáng đứng",
    recommendedCategories: ["Fashions"],
  },
  {
    id: "character_lock",
    label: "Character / Subject Lock",
    badge: "AI PROMPTS · ANIME",
    description:
      "Giữ nguyên diện mạo nhân vật hoặc sản phẩm mẫu; đổi tư thế, góc máy, hành động và bối cảnh",
    recommendedCategories: ["AI Prompts", "Anime"],
  },
  {
    id: "layout_map",
    label: "Layout & Lighting Map",
    badge: "WALLPAPER · POSTER",
    description:
      "Khóa khung bố cục hình học, tỷ lệ khoảng trống & ánh sáng/bảng màu; thay chủ thể bên trong bằng chủ đề mới",
    recommendedCategories: ["Wallpaper", "Posters & Visuals", "Photography Topics"],
  },
  {
    id: "subject_keep",
    label: "Close Sibling",
    badge: "CLOSE",
    description:
      "Biến tấu rất sát ảnh gốc: giữ nguyên bề mặt & chủ thể chính, chỉ đổi nhẹ bố cục và chi tiết phụ",
    recommendedCategories: [],
  },
  {
    id: "style_only",
    label: "Pure Style DNA",
    badge: "LOOSE",
    description:
      "Tự do nhất: chỉ mượn bút pháp nghệ thuật & bảng màu từ ảnh mẫu để dựng cảnh mới hoàn toàn",
    recommendedCategories: [],
  },
]

export const DEFAULT_SUBJECT_FOCUS_WEIGHTS: SubjectFocusWeights = {
  hero_spotlight: 65,
  balanced: 25,
  detail_flatlay: 10,
}

export const SUBJECT_FOCUS_OPTIONS: ReadonlyArray<{
  id: SubjectFocusMode
  label: string
  shortLabel: string
  badge: string
  description: string
}> = [
  {
    id: "balanced",
    label: "Balanced Scene",
    shortLabel: "Balanced",
    badge: "100% SCENE",
    description:
      "Cân bằng tự nhiên giữa tổng thể phối đồ / bối cảnh và chủ thể",
  },
  {
    id: "hero_spotlight",
    label: "Hero Spotlight",
    shortLabel: "Hero 75%",
    badge: "HERO FOCUS",
    description:
      "Tập trung món đồ chính (70–75% khung, làm dịu đồ phụ trơn màu, cấm vật cản)",
  },
  {
    id: "detail_flatlay",
    label: "Detail & Flatlay",
    shortLabel: "Detail/Flatlay",
    badge: "TEXTURE",
    description:
      "Cận cảnh sớ vải/đường may hoặc trải phẳng sản phẩm gọn sạch",
  },
  {
    id: "weighted_mix",
    label: "Weighted Mix (%)",
    shortLabel: "Mix %",
    badge: "CUSTOM %",
    description:
      "Trộn tỷ lệ % tùy chọn giữa Hero Spotlight, Balanced và Detail trong cùng 1 bộ",
  },
]

export const SUBJECT_FOCUS_MIX_PRESETS: ReadonlyArray<{
  label: string
  note: string
  weights: SubjectFocusWeights
}> = [
  {
    label: "70 / 20 / 10",
    note: "Ưu tiên Hero mạnh",
    weights: { hero_spotlight: 70, balanced: 20, detail_flatlay: 10 },
  },
  {
    label: "65 / 25 / 10",
    note: "Chuẩn Lookbook",
    weights: { hero_spotlight: 65, balanced: 25, detail_flatlay: 10 },
  },
  {
    label: "60 / 40 / 0",
    note: "Hero + Toàn cảnh",
    weights: { hero_spotlight: 60, balanced: 40, detail_flatlay: 0 },
  },
  {
    label: "50 / 20 / 30",
    note: "Hero + Chất vải",
    weights: { hero_spotlight: 50, balanced: 20, detail_flatlay: 30 },
  },
]

export function rebalanceFocusWeights(
  current: SubjectFocusWeights,
  changedKey: keyof SubjectFocusWeights,
  rawNextVal: number
): SubjectFocusWeights {
  const clamped = Math.max(0, Math.min(100, Math.round(Number(rawNextVal) || 0)))
  const remaining = 100 - clamped
  const otherKeys = (
    ["hero_spotlight", "balanced", "detail_flatlay"] as const
  ).filter((k) => k !== changedKey)
  const [k1, k2] = otherKeys
  const otherSum = Math.max(0, (current[k1] || 0) + (current[k2] || 0))

  let v1 = 0
  let v2 = 0
  if (remaining > 0) {
    if (otherSum > 0) {
      v1 = Math.round((remaining * (current[k1] || 0)) / otherSum)
      v2 = remaining - v1
    } else {
      v1 = remaining
      v2 = 0
    }
  }
  return {
    ...current,
    [changedKey]: clamped,
    [k1]: v1,
    [k2]: v2,
  }
}

export function computeFocusQuotasPreview(
  totalShots: number,
  weights: SubjectFocusWeights
): SubjectFocusWeights {
  const n = Math.max(1, Math.round(totalShots || 1))
  const keys = ["hero_spotlight", "balanced", "detail_flatlay"] as const
  const sumW =
    Math.max(0, weights.hero_spotlight) +
      Math.max(0, weights.balanced) +
      Math.max(0, weights.detail_flatlay) || 100
  const exact = {
    hero_spotlight: (Math.max(0, weights.hero_spotlight) * n) / sumW,
    balanced: (Math.max(0, weights.balanced) * n) / sumW,
    detail_flatlay: (Math.max(0, weights.detail_flatlay) * n) / sumW,
  }
  const out: SubjectFocusWeights = {
    hero_spotlight: Math.floor(exact.hero_spotlight),
    balanced: Math.floor(exact.balanced),
    detail_flatlay: Math.floor(exact.detail_flatlay),
  }
  const rem = n - (out.hero_spotlight + out.balanced + out.detail_flatlay)
  if (rem > 0) {
    const ranked = [...keys].sort(
      (a, b) => exact[b] - out[b] - (exact[a] - out[a]) || weights[b] - weights[a]
    )
    for (let i = 0; i < rem; i++) {
      out[ranked[i % ranked.length]] += 1
    }
  }
  return out
}

export function detectEnglishSubjectZoneLabel(
  theme: string,
  category = ""
): { zone: string; summary: string } {
  const txt = (theme || "").trim()
  const catLow = (category || "").trim().toLowerCase()
  if (
    /\b(?:dress|dresses|gowns?|sundress|maxi\s+dress|midi\s+dress|mini\s+dress|a[- ]line\s+dress|shift\s+dress|wrap\s+dress|slip\s+dress|bodycon|jumpsuits?|rompers?|overalls|playsuits?|pantsuits?|co[- ]?ords?)\b/i.test(
      txt
    )
  ) {
    return {
      zone: "full_garment",
      summary: "Dress / Full garment · Standing 3/4–full silhouette, unobstructed waist",
    }
  }
  if (
    /\b(?:pants|trousers|jeans|denim|slacks|chinos|joggers|sweatpants|leggings|cargos?|culottes|palazzo|wide[- ]leg|flares?|shorts|bermudas?|skirts?|skorts?)\b/i.test(
      txt
    )
  ) {
    return {
      zone: "lower_garment",
      summary: "Lower garment · Standing waist-to-ankle (no seated), tucked plain top",
    }
  }
  if (
    /\b(?:sweaters?|cardigans?|pullovers?|knitwear|jumpers?|turtlenecks?|vests?|waistcoats?|hoodies?|sweatshirts?|blouses?|shirts?|t[- ]?shirts?|tees?|tank\s+tops?|crop\s+tops?|halter\s+tops?|tube\s+tops?|camisoles?|corsets?|bodysuits?|blazers?|jackets?|coats?|trench\s+coats?|puffers?|shackets?|parkas?|polos?|tunics?|jerseys?)\b/i.test(
      txt
    ) ||
    (catLow === "fashions" && /\btops?\b/i.test(txt))
  ) {
    return {
      zone: "upper_garment",
      summary: "Upper garment · Waist-up 75% crop, plain neutral bottoms, no outer coat",
    }
  }
  if (
    /\b(?:shoes?|boots?|sneakers?|heels?|stilettos?|loafers?|sandals?|mules?|flats?|pumps?|oxfords?|clogs?|slippers?|bags?|handbags?|totes?|purses?|backpacks?|clutches?|crossbody|necklaces?|chokers?|pendants?|earrings?|bracelets?|bangles?|rings?|watches?|sunglasses|eyeglasses|belts?|scarves|scarf|hats?|beanies?|caps?|berets?|headbands?|hair\s+clips?)\b/i.test(
      txt
    )
  ) {
    return {
      zone: "footwear_accessory",
      summary: "Footwear / Accessory · Tight 70% focal crop, muted attire",
    }
  }
  return {
    zone: "generic_hero",
    summary: "Primary subject · 70–75% focal framing, uncluttered ground",
  }
}

export const REALISM_MODE_OPTIONS: ReadonlyArray<{
  id: RealismMode
  label: string
  shortLabel: string
  badge: string
  description: string
}> = [
  {
    id: "real_world",
    label: "Đời thực 100%",
    shortLabel: "100% Real-world",
    badge: "ANTI-AI · REAL CRAFT",
    description:
      "Khử bóng nhựa AI & khóa vật lý thật (mực xăm phẳng dưới da thật, nét chì nằm trong thớ giấy, ảnh chụp đời thường + hạt cảm biến tự nhiên)",
  },
  {
    id: "studio_clean",
    label: "Chỉnh chu Studio",
    shortLabel: "Studio clean",
    badge: "POSTER · WALLPAPER",
    description:
      "Ánh sáng gọn sạch cho Wallpaper, Poster & sản phẩm thương mại nhưng vẫn giữ bề mặt vật liệu tự nhiên, không giả nhựa CGI",
  },
  {
    id: "creative_fantasy",
    label: "Giả tưởng / Tự do",
    shortLabel: "Creative fantasy",
    badge: "ANIME · CONCEPT",
    description:
      "Mở khóa hoàn toàn hiệu ứng 3D nổi, phát sáng, siêu thực & phép thuật cho Anime hoặc Concept Art",
  },
]

export function getRecommendedRealismModeForCategory(
  category: string
): RealismMode {
  const low = (category || "").trim().toLowerCase()
  if (low === "anime" || low.includes("anime")) {
    return "creative_fantasy"
  }
  if (
    low === "wallpaper" ||
    low === "posters & visuals" ||
    low.includes("wallpaper") ||
    low.includes("poster")
  ) {
    return "studio_clean"
  }
  return "real_world"
}

export function getRecommendedRefModeForCategory(
  category: string
): ReferenceStrengthMode {
  const low = (category || "").trim().toLowerCase()
  if (low === "fashions" || low.includes("fashion") || low.includes("outfit")) {
    return "fashion_vibe"
  }
  if (low === "ai prompts" || low === "anime") {
    return "character_lock"
  }
  if (
    low === "wallpaper" ||
    low === "posters & visuals" ||
    low === "photography topics"
  ) {
    return "layout_map"
  }
  return "balanced"
}

const UPPER_ACRONYMS = new Set([
  "ai", "seo", "3d", "2d", "4k", "8k", "hd", "ui", "ux", "tv", "diy", "led", "uv", "rgb", "y2k",
])

export function formatPicassyKeyword(rawText?: string | null): string {
  let s = (rawText || "").trim()
  if (!s) return ""
  s = s.replace(/\.(?:png|jpe?g|webp|gif|avif)$/i, "").trim()
  if (/^\d{3}_[a-zA-Z]/.test(s)) {
    s = s.replace(/^\d{3}_+/, "")
  } else if (/[-_][a-zA-Z].*[-_]\d+$/.test(s) || /^[a-zA-Z][a-zA-Z0-9]*[-_]\d+$/.test(s)) {
    s = s.replace(/[-_]\d+$/, "")
  }
  s = s.replace(/[-_]+/g, " ").replace(/\s+/g, " ").trim()
  if (!s) return ""
  return s
    .split(" ")
    .filter(Boolean)
    .map((w) => {
      const low = w.toLowerCase()
      if (UPPER_ACRONYMS.has(low)) return low.toUpperCase()
      if (w.length >= 2 && w === w.toUpperCase()) return w
      if (/^\d+[a-zA-Z]+$/.test(w)) return w.toLowerCase()
      return w.charAt(0).toUpperCase() + w.slice(1)
    })
    .join(" ")
}

export function formatPicassySentenceCase(rawText?: string | null): string {
  const s = (rawText || "").replace(/\s+/g, " ").trim()
  if (!s) return ""
  let sentenceStart = true
  return s
    .split(" ")
    .filter(Boolean)
    .map((tok) => {
      const rebuilt = tok
        .split("-")
        .map((sub, idx) => {
          const m = sub.match(/^([^\p{L}\p{N}]*)([\p{L}\p{N}]+)([^\p{L}\p{N}]*)$/u)
          if (!m) return sub
          const [, lead, core, trail] = m
          const low = core.toLowerCase()
          let formatted = low
          if (UPPER_ACRONYMS.has(low)) {
            formatted = low.toUpperCase()
            if (idx === 0) sentenceStart = false
          } else if (sentenceStart && idx === 0) {
            formatted = /^\p{L}/u.test(low) ? low.charAt(0).toUpperCase() + low.slice(1) : low
            sentenceStart = false
          }
          return `${lead}${formatted}${trail}`
        })
        .join("-")

      const strippedEnd = rebuilt.replace(/["'”’)\]}]+$/u, "")
      if (/[.!?]$/.test(strippedEnd)) {
        sentenceStart = true
      }
      return rebuilt
    })
    .join(" ")
}
export type ExportImageFormat = "original" | "png" | "jpg" | "webp"
export type FilenameStyle = "picassy_slug" | "studio_seq"
export type MetadataProviderType =
  | "auto"
  | "gemini"
  | "openai"
  | "openai_compatible"
  | "browser_cdp"
  | "template"
export type MetadataVisionMode = "thumbnail_512" | "text_only"

export interface CdpSlotStatus {
  slot_id: number
  label: string
  port: number
  profile_name: string
  profile_dir?: string
  enabled: boolean
  connected: boolean
  online: boolean
  windowless?: boolean
  page_count?: number
  browser?: string | null
  endpoint?: string
  open_engines?: string[]
  active_job_id?: number | null
  active_generation_id?: number | null
}

export const EXPORT_IMAGE_FORMAT_OPTIONS: ReadonlyArray<{
  id: ExportImageFormat
  label: string
  shortLabel: string
  badge: string
  description: string
}> = [
  {
    id: "original",
    label: "Original (Gốc)",
    shortLabel: "Original",
    badge: "AUTO",
    description: "Giữ nguyên byte & định dạng gốc từ AI",
  },
  {
    id: "png",
    label: "PNG (.png)",
    shortLabel: "PNG",
    badge: "LOSSLESS",
    description: "Không nén mất dữ liệu, độ nét cao nhất",
  },
  {
    id: "jpg",
    label: "JPEG (.jpg)",
    shortLabel: "JPG",
    badge: "LIGHT",
    description: "File nhẹ, tương thích mọi nền tảng web",
  },
  {
    id: "webp",
    label: "WebP (.webp)",
    shortLabel: "WebP",
    badge: "COMPACT",
    description: "Tối ưu dung lượng nhẹ, giữ chất lượng cao",
  },
]

export type GenerationStatus =
  | "planned"
  | "generating"
  | "metadata_pending"
  | "completed"
  | "failed"
  | "cancelled"

export type JobStatus =
  | "draft"
  | "planned"
  | "running"
  | "paused"
  | "completed"
  | "completed_with_errors"
  | "cancelled"
  | "failed"

export interface ReferenceItem {
  id: number
  source_type: "local_upload" | "pinterest"
  source_ref: string
  title: string
  file_path: string
  filename: string
  mime_type: string
  width: number
  height: number
  file_size: number
  md5: string
  dhash: string
  usage_rights: string
  exists_on_disk: boolean
  created_at: string
}

export interface EnabledFixed {
  subject?: boolean
  style?: boolean
  color_palette?: boolean
  brand_mood?: boolean
}

export interface FixedElements {
  subject?: string
  style?: string
  color_palette?: string
  brand_mood?: string
  enabled_fixed?: EnabledFixed
}

export interface EnabledAxes {
  camera_angles?: boolean
  compositions?: boolean
  lighting?: boolean
  atmospheres?: boolean
  color_palettes?: boolean
  surface_mediums?: boolean
  custom_axis?: boolean
  custom_axis_2?: boolean
}

export type AspectRatioWeights = Record<string, number>

export interface TurnVariationAxes {
  camera_angle?: string
  composition?: string
  lighting?: string
  atmosphere?: string
  color_palette?: string
  surface_medium?: string
  custom_axis?: string
  custom_axis_label?: string
  custom_axis_2?: string
  custom_axis_2_label?: string
  reverse_prompt_ready?: boolean
  reverse_prompt_source?: string
  focus_tier?: "balanced" | "hero_spotlight" | "detail_flatlay"
  aspect_ratio?: string
}

export interface JobVariationAxesPool {
  camera_angles?: string[]
  compositions?: string[]
  lighting?: string[]
  atmospheres?: string[]
  color_palettes?: string[]
  surface_mediums?: string[]
  custom_axis?: string[]
  custom_axis_label?: string
  custom_axis_2?: string[]
  custom_axis_2_label?: string
  enabled_axes?: EnabledAxes
}

export interface GenerationItem {
  id: number
  job_id: number
  index_num: number
  prompt_final: string
  fixed_elements: FixedElements
  variation_axes: TurnVariationAxes
  reference_id: number | null
  reference: ReferenceItem | null
  is_locked: boolean
  is_peak?: boolean
  aspect_ratio?: string
  model: string
  status: GenerationStatus
  title: string
  caption: string
  description: string
  alt_text?: string
  hashtags: string
  tags?: string
  image_file: string
  image_path: string
  sidecar_file: string
  caption_file: string
  mime_type: string
  width: number
  height: number
  file_size: number
  md5: string
  dhash: string
  duplicate_warning: string
  error: string
  created_at: string
  updated_at: string
  completed_at: string | null
}

export interface JobCounts {
  total: number
  planned: number
  generating: number
  metadata_pending: number
  completed: number
  failed: number
  cancelled: number
  duplicates: number
}

export interface ImageSetJob {
  id: number
  theme: string
  slug: string
  primary_tag?: string
  subject_tags?: string[]
  tag_domain?: string
  auto_map_tags?: boolean
  reverse_prompt_config?: ReversePromptConfig
  category?: string
  filename_style?: FilenameStyle
  preferred_cdp_slot?: number
  active_cdp_slot?: number
  base_prompt: string
  reference_mode: ReferenceMode
  reference_strength?: ReferenceStrengthMode
  carrier_override?: CarrierOverrideMode
  realism_mode?: RealismMode
  subject_focus?: SubjectFocusMode
  subject_focus_weights?: SubjectFocusWeights
  run_mode: RunMode
  target_count: number
  batch_size: number
  session_cap: number
  cycle_references: boolean
  aspect_ratio: string
  aspect_ratio_weights?: AspectRatioWeights
  metadata_language: string
  metadata_export_mode: MetadataExportMode
  include_prompt_csv?: boolean
  export_image_format?: ExportImageFormat
  caption_prompt: string
  use_ai_caption_prompt: boolean
  optimize_prompt_english: boolean
  model: string
  export_dir: string
  preset_id: string
  fixed_elements: FixedElements
  variation_axes: JobVariationAxesPool
  reference_ids: number[]
  references: ReferenceItem[]
  generations: GenerationItem[]
  counts: JobCounts
  status: JobStatus
  current_step: string
  error: string
  created_at: string
  updated_at: string
  completed_at: string | null
}

export interface ProviderModel {
  id: string
  label: string
  provider: string
  engine: string
  mode: "browser_cdp" | "official_api"
  supports_reference_image: boolean
  max_reference_images_per_turn: number
  supported_aspect_ratios: string[]
  supported_formats: string[]
  max_concurrency: number
  rate_limit_note: string
  cost_estimate: string
  ready: boolean
  tab_open?: boolean
  status_label: string
}

export interface StudioPreset {
  id: string
  label: string
  description: string
  fixed_elements: FixedElements
  variation_axes: JobVariationAxesPool
}

export interface CaptionStylePreset {
  id: string
  label: string
  prompt: string
}

export interface StudioSettings {
  default_model: string
  default_target_count: number
  default_batch_size: number
  default_session_cap: number
  default_aspect_ratio: string
  default_metadata_language: string
  default_metadata_export_mode?: MetadataExportMode
  default_include_prompt_policy?: IncludePromptPolicy
  prompt_csv_categories?: string[]
  default_filename_style?: FilenameStyle
  default_caption_prompt?: string
  use_ai_caption_prompt?: boolean
  metadata_provider?: MetadataProviderType
  metadata_model?: string
  metadata_api_base_url?: string
  metadata_api_key?: string
  metadata_api_key_configured?: boolean
  metadata_vision_mode?: MetadataVisionMode
  picassy_categories?: string[]
  tag_mapping_enabled?: boolean
  tag_mapping_max_tags?: number
  tag_mapping_keep_primary?: boolean
  tag_mapping_ai_rerank?: boolean
  cdp_slots?: Array<Pick<CdpSlotStatus, "slot_id" | "port" | "label" | "enabled"> & Partial<CdpSlotStatus>>
  allow_shared_job_multi_slot?: boolean
  pinterest_cdp_enabled?: boolean
  pinterest_cdp_port?: number
  pinterest_auto_curate_engine?: PinterestAutoCurateEngine
  optimize_prompt_english: boolean
  default_realism_mode?: RealismMode
  natural_sensor_grain?: boolean
  realism_finish_preset?: RealismFinishPreset
  realism_finish_strength?: number
  remove_watermark?: boolean
  fresh_chat_per_turn?: boolean
  max_turn_retries?: number
  cdp_recycle_tab_interval?: number
  reference_similarity_check?: boolean
  drop_ref_on_similarity_retry?: boolean
  reference_mode_profiles?: Record<string, Partial<ReferenceModeProfile>>
  export_root_dir: string
  export_image_format: ExportImageFormat
  max_concurrency: number
  dhash_warning_threshold: number
  gemini_api_key: string
  gemini_api_key_configured?: boolean
  openai_api_key: string
  openai_api_key_configured?: boolean
  pinterest_access_token: string
  pinterest_access_token_configured?: boolean
}

export interface CdpStatus {
  slot_id?: number
  port?: number
  connected: boolean
  online: boolean
  browser: string | null
  endpoint: string
  open_engines: string[]
}

export type PinterestAutoCurateEngine =
  | "muse_cdp"
  | "vision_api"
  | "mechanical_only"

export interface PinterestCdpStatus {
  connected: boolean
  port: number
  profile_name: string
  page_count: number
  pinterest_tab_open: boolean
  browser: string
}

export interface AutoCurateReferencesPayload {
  query_or_url: string
  theme?: string
  category?: string
  limit?: number
  curate?: boolean
  curator_engine?: PinterestAutoCurateEngine
  reuse_local_pool?: boolean
  include_related?: boolean
}

export interface AutoCurateReferencesResponse {
  input_info: { kind: string; label: string; url: string }
  count: number
  references: ReferenceItem[]
  reused_count: number
  harvested_count: number
  mechanical_kept: number
  curated_via: string
  discovery_via: string
  auth_required?: boolean
  auth_message?: string
}

export interface SystemStatusResponse {
  ok: boolean
  cdp: CdpStatus
  cdp_slots?: CdpSlotStatus[]
  pinterest_cdp?: PinterestCdpStatus
  providers: ProviderModel[]
  presets: StudioPreset[]
  caption_style_presets?: CaptionStylePreset[]
  default_caption_prompt?: string
  aspect_ratios: string[]
  metadata_languages: string[]
  metadata_export_modes?: MetadataExportMode[]
  include_prompt_policies?: IncludePromptPolicy[]
  export_image_formats?: ExportImageFormat[]
  filename_styles?: FilenameStyle[]
  reference_strength_modes?: ReferenceStrengthMode[]
  carrier_override_modes?: CarrierOverrideMode[]
  realism_modes?: RealismMode[]
  subject_focus_modes?: SubjectFocusMode[]
  default_subject_focus_weights?: SubjectFocusWeights
  reference_profiles?: Record<ReferenceStrengthMode, ReferenceModeProfile>
  factory_reference_profiles?: Record<ReferenceStrengthMode, ReferenceModeProfile>
  metadata_providers?: MetadataProviderType[]
  metadata_model_presets?: Array<{
    id: string
    label: string
    provider: string
  }>
  metadata_vision_modes?: MetadataVisionMode[]
  picassy_categories?: string[]
  settings: StudioSettings
  summary: {
    total_jobs: number
    running_jobs: number
    completed_images: number
  }
}

export interface ActivityLog {
  id: number
  job_id: number | null
  generation_id: number | null
  level: string
  stage: string
  message: string
  created_at: string
}

export interface CreateJobPayload {
  theme: string
  base_prompt?: string
  primary_tag?: string
  subject_tags?: string[]
  tag_domain?: string
  auto_map_tags?: boolean
  reverse_prompt_config?: ReversePromptConfig
  category?: string
  filename_style?: FilenameStyle
  preferred_cdp_slot?: number
  reference_mode: ReferenceMode
  reference_strength?: ReferenceStrengthMode
  carrier_override?: CarrierOverrideMode
  realism_mode?: RealismMode
  subject_focus?: SubjectFocusMode
  subject_focus_weights?: SubjectFocusWeights
  run_mode: RunMode
  target_count: number
  batch_size: number
  session_cap: number
  cycle_references: boolean
  aspect_ratio: string
  aspect_ratio_weights?: AspectRatioWeights
  metadata_language: string
  metadata_export_mode?: MetadataExportMode
  include_prompt_csv?: boolean
  export_image_format?: ExportImageFormat
  caption_prompt?: string
  use_ai_caption_prompt?: boolean
  optimize_prompt_english: boolean
  model: string
  export_root_dir?: string
  preset_id?: string
  fixed_elements?: FixedElements
  variation_axes?: JobVariationAxesPool
  reference_ids?: number[]
  auto_start?: boolean
  replan_unlocked?: boolean
}

async function apiJson<T>(
  url: string,
  init?: RequestInit,
  timeoutMs = 20000
): Promise<T> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  let res: Response
  try {
    res = await fetch(url, {
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers || {}),
      },
      ...init,
      signal: init?.signal || controller.signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s.`)
    }
    throw err
  } finally {
    window.clearTimeout(timer)
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const data = await res.json()
      detail = data.detail || data.message || detail
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  return res.json()
}

export async function fetchSystemStatus(): Promise<SystemStatusResponse> {
  return apiJson<SystemStatusResponse>("/api/system/status")
}

export async function fetchJobs(includeGenerations = false): Promise<ImageSetJob[]> {
  const data = await apiJson<{ jobs: ImageSetJob[] }>(
    `/api/jobs?include_generations=${includeGenerations ? "true" : "false"}`
  )
  return data.jobs || []
}

export async function fetchJob(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}`)
  return data.job
}

export async function createJob(payload: CreateJobPayload): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>("/api/jobs", {
    method: "POST",
    body: JSON.stringify(payload),
  })
  return data.job
}

export interface ParsedTagCsvColumn {
  name: string
  tags: string[]
}

export interface ParseTagCsvResponse {
  filename: string
  columns: ParsedTagCsvColumn[]
  existing_tags_lower: string[]
}

export interface BulkQueueJobsPayload {
  tags: string[]
  category: string
  target_count: number
  model: string
  aspect_ratio: string
  aspect_ratio_weights?: Record<string, number> | null
  export_image_format: ExportImageFormat
  auto_map_tags: boolean
  metadata_language?: string
  metadata_export_mode?: MetadataExportMode
  include_prompt_csv?: boolean | null
  realism_mode?: RealismMode
  preferred_cdp_slot?: number
  reverse_prompt_config?: Partial<ReversePromptConfig>
  skip_existing: boolean
  max_jobs?: number
  auto_start: boolean
}

export interface BulkQueueJobsResponse {
  created_count: number
  skipped_existing: string[]
  created_job_ids: number[]
  jobs: ImageSetJob[]
}

export async function parseYoloTagCsv(file: File): Promise<ParseTagCsvResponse> {
  const form = new FormData()
  form.append("file", file)
  const res = await fetch("/api/jobs/parse-tag-csv", {
    method: "POST",
    body: form,
  })
  if (!res.ok) {
    let detail = `CSV parse failed (${res.status})`
    try {
      const err = await res.json()
      if (err?.detail) detail = String(err.detail)
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  return res.json()
}

export async function bulkQueueYoloJobs(
  payload: BulkQueueJobsPayload
): Promise<BulkQueueJobsResponse> {
  return apiJson<BulkQueueJobsResponse>("/api/jobs/bulk-queue", {
    method: "POST",
    body: JSON.stringify(payload),
  })
}

export async function pauseAllJobs(): Promise<{ paused_count: number; paused_job_ids: number[] }> {
  return apiJson<{ paused_count: number; paused_job_ids: number[] }>("/api/jobs/pause-all", {
    method: "POST",
  })
}

export async function resumeAllJobs(
  jobIdsOrOpts?: number[] | { jobIds?: number[]; onlyYoloAuto?: boolean }
): Promise<{ resumed_count: number; resumed_job_ids: number[] }> {
  let body: { job_ids?: number[]; only_yolo_auto: boolean }
  if (Array.isArray(jobIdsOrOpts)) {
    body = { job_ids: jobIdsOrOpts, only_yolo_auto: true }
  } else {
    body = {
      ...(jobIdsOrOpts?.jobIds ? { job_ids: jobIdsOrOpts.jobIds } : {}),
      only_yolo_auto: jobIdsOrOpts?.onlyYoloAuto ?? true,
    }
  }
  return apiJson<{ resumed_count: number; resumed_job_ids: number[] }>("/api/jobs/resume-all", {
    method: "POST",
    body: JSON.stringify(body),
  })
}

export async function updateJob(
  jobId: number,
  updates: Partial<CreateJobPayload>
): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}`, {
    method: "PATCH",
    body: JSON.stringify(updates),
  })
  return data.job
}

export async function regenerateAllJobMetadata(
  jobId: number,
  useBrowserTurn = false
): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(
    `/api/jobs/${jobId}/metadata/regenerate`,
    {
      method: "POST",
      body: JSON.stringify({ use_browser_turn: useBrowserTurn }),
    }
  )
  return data.job
}

export async function removeJobWatermarks(jobId: number): Promise<{
  job: ImageSetJob
  cleaned_count: number
  skipped_count: number
}> {
  return apiJson<{
    job: ImageSetJob
    cleaned_count: number
    skipped_count: number
  }>(`/api/jobs/${jobId}/remove-watermarks`, {
    method: "POST",
  })
}

export async function replanJob(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}/replan`, {
    method: "POST",
  })
  return data.job
}

export async function rewriteJobPlanPrompts(
  jobId: number,
  options: { use_browser_turn?: boolean; chunk_size?: number } = {}
): Promise<{
  job: ImageSetJob
  rewritten_count: number
  total_candidates: number
  source: string
  errors: string[]
}> {
  return apiJson<{
    job: ImageSetJob
    rewritten_count: number
    total_candidates: number
    source: string
    errors: string[]
  }>(
    `/api/jobs/${jobId}/rewrite-prompts`,
    {
      method: "POST",
      body: JSON.stringify(options),
    },
    240000
  )
}

export async function addGenerationTurn(
  jobId: number,
  payload: {
    prompt_final?: string
    reference_id?: number | null
    variation_axes?: TurnVariationAxes
  }
): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(
    `/api/jobs/${jobId}/generations`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  )
  return data.job
}

export async function deleteJob(
  jobId: number,
  deleteFiles = false
): Promise<void> {
  await apiJson(`/api/jobs/${jobId}?delete_files=${deleteFiles}`, {
    method: "DELETE",
  })
}

export async function startJob(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}/start`, {
    method: "POST",
  })
  return data.job
}

export async function pauseJob(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}/pause`, {
    method: "POST",
  })
  return data.job
}

export async function resumeJob(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}/resume`, {
    method: "POST",
  })
  return data.job
}

export async function cancelJob(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/jobs/${jobId}/cancel`, {
    method: "POST",
  })
  return data.job
}

export async function retryFailedTurns(jobId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(
    `/api/jobs/${jobId}/retry-failed`,
    {
      method: "POST",
    }
  )
  return data.job
}

export async function updateGeneration(
  genId: number,
  updates: {
    prompt_final?: string
    reference_id?: number | null
    clear_reference?: boolean
    is_locked?: boolean
    is_peak?: boolean
    title?: string
    caption?: string
    description?: string
    alt_text?: string
    hashtags?: string
    tags?: string
    aspect_ratio?: string
    variation_axes?: TurnVariationAxes
    fixed_elements?: FixedElements
  }
): Promise<{ generation: GenerationItem; job: ImageSetJob }> {
  return apiJson<{ generation: GenerationItem; job: ImageSetJob }>(
    `/api/generations/${genId}`,
    {
      method: "PATCH",
      body: JSON.stringify(updates),
    }
  )
}

export async function deleteGeneration(genId: number): Promise<ImageSetJob> {
  const data = await apiJson<{ job: ImageSetJob }>(`/api/generations/${genId}`, {
    method: "DELETE",
  })
  return data.job
}

export async function bulkDeleteGenerations(
  jobId: number,
  generationIds: number[]
): Promise<{ deleted_count: number; job: ImageSetJob }> {
  return apiJson<{ deleted_count: number; job: ImageSetJob }>(
    `/api/jobs/${jobId}/generations/bulk-delete`,
    {
      method: "POST",
      body: JSON.stringify({ generation_ids: generationIds }),
    }
  )
}

export async function reconcileJobExportFolder(jobId: number): Promise<{
  removed_missing: number
  reindexed: number
  job: ImageSetJob | null
}> {
  return apiJson<{
    removed_missing: number
    reindexed: number
    job: ImageSetJob | null
  }>(`/api/jobs/${jobId}/reconcile-folder`, {
    method: "POST",
  })
}

export async function skipGeneration(
  genId: number
): Promise<{ generation: GenerationItem; job: ImageSetJob }> {
  return apiJson<{ generation: GenerationItem; job: ImageSetJob }>(
    `/api/generations/${genId}/skip`,
    {
      method: "POST",
    }
  )
}

export interface RetryShotOptions {
  mutate_axes?: boolean
  strong_anti_clone?: boolean
  reference_strength_override?: ReferenceStrengthMode
  drop_reference?: boolean
  reference_id?: number | null
  prompt_final?: string
}

export async function retryGeneration(
  genId: number,
  mutateOrOptions: boolean | RetryShotOptions = false
): Promise<{ generation: GenerationItem; job: ImageSetJob }> {
  const bodyPayload: RetryShotOptions =
    typeof mutateOrOptions === "boolean"
      ? { mutate_axes: mutateOrOptions }
      : mutateOrOptions
  return apiJson<{ generation: GenerationItem; job: ImageSetJob }>(
    `/api/generations/${genId}/retry`,
    {
      method: "POST",
      body: JSON.stringify(bodyPayload),
    }
  )
}

export async function syncAllJobsPromptCsv(
  applyCategoryDefaults = true
): Promise<{
  ok: boolean
  scanned_jobs: number
  updated_jobs: number
  rewritten_csvs: number
}> {
  return apiJson(`/api/jobs/sync-prompt-csv`, {
    method: "POST",
    body: JSON.stringify({ apply_category_defaults: applyCategoryDefaults }),
  })
}

export interface MetadataSampleRow {
  index_num: number
  title: string
  description: string
  alt_text: string
}

export async function testMetadataWriter(payload: {
  primary_tag?: string
  category?: string
  metadata_language?: string
  settings_override?: Partial<StudioSettings>
}): Promise<{
  used_ai_api: boolean
  active_model: string
  provider: string
  source_label: string
  samples: MetadataSampleRow[]
}> {
  return apiJson(`/api/metadata/test`, {
    method: "POST",
    body: JSON.stringify(payload),
  })
}

export async function retryGenerationMetadata(
  genId: number,
  useBrowserTurn = false
): Promise<{ generation: GenerationItem; job: ImageSetJob }> {
  return apiJson<{ generation: GenerationItem; job: ImageSetJob }>(
    `/api/generations/${genId}/metadata/retry`,
    {
      method: "POST",
      body: JSON.stringify({ use_browser_turn: useBrowserTurn }),
    }
  )
}

export async function fetchReferences(
  sourceType?: "local_upload" | "pinterest"
): Promise<ReferenceItem[]> {
  const q = sourceType ? `?source_type=${sourceType}` : ""
  const data = await apiJson<{ references: ReferenceItem[] }>(`/api/references${q}`)
  return data.references || []
}

export async function uploadReferenceFiles(
  files: File[]
): Promise<ReferenceItem[]> {
  const form = new FormData()
  for (const f of files) {
    form.append("files", f)
  }
  const res = await fetch("/api/references/upload", {
    method: "POST",
    body: form,
  })
  if (!res.ok) {
    let detail = `Upload failed (${res.status})`
    try {
      const err = await res.json()
      detail = err.detail || detail
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  const data = await res.json()
  return data.references || []
}

export async function discoverPinterestReferences(
  queryOrUrl: string,
  limit = 6
): Promise<{
  input_info: { kind: string; label: string; url: string }
  api_token_configured: boolean
  discovery_via?: string
  auth_required?: boolean
  auth_message?: string
  count: number
  references: ReferenceItem[]
}> {
  return apiJson(
    "/api/references/pinterest/discover",
    {
      method: "POST",
      body: JSON.stringify({ query_or_url: queryOrUrl, limit }),
    },
    Math.max(120000, limit * 8000)
  )
}

export async function fetchPinterestCdpStatus(force = false): Promise<{
  pinterest_cdp: PinterestCdpStatus
  enabled: boolean
  curator_engine: PinterestAutoCurateEngine
}> {
  return apiJson(`/api/references/pinterest/cdp/status?force=${force ? "true" : "false"}`)
}

export async function launchPinterestCdp(
  forceRestart = false,
  port?: number
): Promise<{
  launched: boolean
  success: boolean
  already_running: boolean
  port: number
  profile_name: string
  message: string
  status: PinterestCdpStatus
}> {
  return apiJson("/api/references/pinterest/cdp/launch", {
    method: "POST",
    body: JSON.stringify({ force_restart: forceRestart, ...(port ? { port } : {}) }),
  })
}

export async function autoCuratePinterestReferences(
  payload: AutoCurateReferencesPayload
): Promise<AutoCurateReferencesResponse> {
  return apiJson<AutoCurateReferencesResponse>(
    "/api/references/auto-curate",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    Math.max(180000, (payload.limit || 10) * 12000)
  )
}

export async function deleteReference(refId: number): Promise<void> {
  await apiJson(`/api/references/${refId}`, { method: "DELETE" })
}

export async function bulkDeleteReferences(options: {
  reference_ids?: number[]
  source_type?: "local_upload" | "pinterest"
  delete_all?: boolean
}): Promise<{ deleted_count: number; deleted_ids: number[] }> {
  return apiJson<{ deleted_count: number; deleted_ids: number[] }>(
    "/api/references/bulk-delete",
    {
      method: "POST",
      body: JSON.stringify(options),
    }
  )
}

export async function openExportFolder(
  jobId: number
): Promise<{ opened: boolean; export_dir: string }> {
  return apiJson(`/api/jobs/${jobId}/open-folder`, { method: "POST" })
}

export async function pickExportFolder(
  jobId?: number,
  saveAsDefault = true
): Promise<{
  cancelled: boolean
  path: string | null
  settings?: StudioSettings
  job?: ImageSetJob | null
}> {
  return apiJson(
    "/api/system/pick-folder",
    {
      method: "POST",
      body: JSON.stringify({ job_id: jobId, save_as_default: saveAsDefault }),
    },
    95000
  )
}

export async function launchCdpBrowser(
  engine = "gemini",
  forceRestart = false,
  slotId = 1
): Promise<{
  launched: boolean
  slot_id?: number
  port?: number
  message: string
  status: CdpStatus
}> {
  return apiJson(
    "/api/providers/cdp/launch",
    {
      method: "POST",
      body: JSON.stringify({
        engine,
        force_restart: forceRestart,
        slot_id: slotId,
      }),
    },
    30000
  )
}

export async function updateStudioSettings(
  updates: Partial<StudioSettings>
): Promise<StudioSettings> {
  const data = await apiJson<{ settings: StudioSettings }>("/api/settings", {
    method: "PUT",
    body: JSON.stringify(updates),
  })
  return data.settings
}

export async function fetchActivityLogs(jobId?: number): Promise<ActivityLog[]> {
  const q = jobId ? `?job_id=${jobId}&limit=120` : "?limit=120"
  const data = await apiJson<{ logs: ActivityLog[] }>(`/api/logs${q}`)
  return data.logs || []
}

export async function resetWorkspace(options: {
  clear_references: boolean
  delete_exports: boolean
}): Promise<void> {
  await apiJson("/api/workspace/reset", {
    method: "POST",
    body: JSON.stringify(options),
  })
}

export function getGenerationImageUrl(
  genId: number,
  updatedAt?: string,
  download = false
): string {
  const params = new URLSearchParams()
  if (download) params.set("download", "true")
  if (updatedAt) params.set("v", updatedAt)
  const qs = params.toString()
  return `/api/generations/${genId}/image${qs ? `?${qs}` : ""}`
}

export type RealismFinishPreset =
  | "natural_matte"
  | "editorial_matte_strong"
  | "film_35mm_candid"
  | "clean_studio"
  | "off"

export interface EditGenerationImagePayload {
  operation: "inpaint" | "force_star" | "natural_grain" | "trim" | "commit_base64"
  source_base64?: string
  mask_base64?: string
  boxes?: Array<{ x: number; y: number; w: number; h: number }>
  trim_percent?: number
  trim_anchor?: "bottom_right" | "center"
  realism_preset?: RealismFinishPreset
  realism_strength?: number
  save_to_disk?: boolean
}

export interface EditGenerationImageResponse {
  saved: boolean
  preview_data_url?: string
  width?: number
  height?: number
  generation?: GenerationItem
  job?: ImageSetJob
}

export async function editGenerationImage(
  genId: number,
  payload: EditGenerationImagePayload
): Promise<EditGenerationImageResponse> {
  return apiJson<EditGenerationImageResponse>(
    `/api/generations/${genId}/edit-image`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    45000
  )
}

export function getReferenceImageUrl(refId: number): string {
  return `/api/references/${refId}/image`
}

export function getJobZipUrl(jobId: number): string {
  return `/api/jobs/${jobId}/zip`
}

export function getJobCsvUrl(jobId: number): string {
  return `/api/jobs/${jobId}/csv`
}

export interface SuggestAxesPayload {
  theme: string
  base_prompt?: string
  model?: string
  reference_ids?: number[]
  use_browser_turn?: boolean
  category?: string
  realism_mode?: RealismMode
}

export interface SuggestAxesResponse {
  fixed_elements: FixedElements
  variation_axes: JobVariationAxesPool
  source: "gemini_api" | "openai_api" | "browser_cdp" | "smart_synthesizer" | "external_import"
  source_label: string
  theme?: string
  base_prompt?: string
  aspect_ratio?: string
  reference_strength?: ReferenceStrengthMode
  realism_mode?: RealismMode
  active_counts?: Record<string, number>
}

export async function suggestVariationAxes(
  payload: SuggestAxesPayload
): Promise<SuggestAxesResponse> {
  return apiJson<SuggestAxesResponse>(
    "/api/axes/suggest",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    60000
  )
}

export async function fetchSampleMasterPrompt(payload: {
  theme?: string
  base_prompt?: string
  template_kind?: string
  target_count?: number
  metadata_language?: string
  category?: string
  realism_mode?: RealismMode
}): Promise<{ prompt: string }> {
  return apiJson<{ prompt: string }>("/api/axes/sample-prompt", {
    method: "POST",
    body: JSON.stringify(payload),
  })
}

export interface TagTaxonomyStats {
  exists: boolean
  file_path: string
  updated_at: string
  total_rows: number
  clean_tags: number
  soft_tags?: number
  filtered_noise: number
  domain_counts?: Record<string, number>
  top_tags: string[]
}

export interface TagDomainOption {
  id: string
  label: string
}

export const TAG_DOMAIN_OPTIONS: ReadonlyArray<TagDomainOption> = [
  { id: "auto", label: "Auto (Category & Tag)" },
  { id: "nail", label: "Nail / Manicure" },
  { id: "living_room", label: "Living Room / Interior" },
  { id: "tattoo", label: "Tattoo / Ink" },
  { id: "fashion", label: "Fashion / Apparel" },
  { id: "portrait_model", label: "Portrait / Model / Poses" },
  { id: "car_vehicle", label: "Car / Vehicle" },
  { id: "art_drawing", label: "Art / Painting / Drawing" },
  { id: "flower", label: "Flower / Botanical" },
  { id: "nature_landscape", label: "Nature / Grass / Landscape" },
  { id: "animal", label: "Animal / Wildlife" },
  { id: "anime_popculture", label: "Anime / Games / Pop" },
  { id: "other_hard", label: "Other Specific Subject" },
  { id: "soft_universal", label: "Soft / Non-Subject Only" },
]

export interface TaxonomyTagHit {
  tag: string
  domain: string
  is_soft: boolean
}

export async function searchTaxonomyTags(
  query: string,
  domain = "all",
  kind: "all" | "hard" | "soft" = "all",
  limit = 20
): Promise<TaxonomyTagHit[]> {
  const qs = new URLSearchParams({
    q: query,
    domain: domain || "all",
    kind,
    limit: String(limit),
  })
  const data = await apiJson<{ tags: TaxonomyTagHit[] }>(
    `/api/tags/search?${qs.toString()}`
  )
  return data.tags || []
}

export async function fetchTagTaxonomyStats(): Promise<TagTaxonomyStats> {
  const data = await apiJson<{ taxonomy: TagTaxonomyStats }>("/api/tags/taxonomy")
  return data.taxonomy
}

export async function uploadTagTaxonomyCsv(
  file: File
): Promise<TagTaxonomyStats> {
  const form = new FormData()
  form.append("file", file)
  const res = await fetch("/api/tags/taxonomy/upload", {
    method: "POST",
    body: form,
  })
  if (!res.ok) {
    let detail = `CSV upload failed (${res.status})`
    try {
      const err = await res.json()
      detail = err.detail || detail
    } catch {
      // ignore
    }
    throw new Error(detail)
  }
  const data = await res.json()
  return data.taxonomy
}

export async function mapJobTagsFromCsv(
  jobId: number,
  options: {
    overwrite_existing?: boolean
    max_tags?: number
    keep_primary?: boolean
  } = {}
): Promise<{
  job: ImageSetJob
  mapped_count: number
  sample: Array<{ index_num: number; tags: string }>
}> {
  return apiJson<{
    job: ImageSetJob
    mapped_count: number
    sample: Array<{ index_num: number; tags: string }>
  }>(`/api/jobs/${jobId}/map-tags`, {
    method: "POST",
    body: JSON.stringify(options),
  })
}

export async function triggerReversePrompts(
  jobId: number,
  options: {
    force_extract?: boolean
    re_mutate_only?: boolean
    chunk_size?: number
  } = {}
): Promise<{
  started: boolean
  running: boolean
  job: ImageSetJob
}> {
  return apiJson<{
    started: boolean
    running: boolean
    job: ImageSetJob
  }>(`/api/jobs/${jobId}/reverse-prompts`, {
    method: "POST",
    body: JSON.stringify(options),
  })
}

export async function fetchReversePromptsStatus(
  jobId: number
): Promise<{
  running: boolean
  result: {
    updated_count: number
    total_candidates: number
    cached_reused: number
    errors: string[]
  } | null
  error: string | null
}> {
  return apiJson(`/api/jobs/${jobId}/reverse-prompts/status`, {
    method: "GET",
  })
}

export async function importExternalAxes(
  rawText: string
): Promise<SuggestAxesResponse> {
  return apiJson<SuggestAxesResponse>("/api/axes/import", {
    method: "POST",
    body: JSON.stringify({ raw_text: rawText }),
  })
}

export type BatchPackageOutputMode = "zip" | "folder"

export interface BatchPackageRequest {
  job_ids: number[]
  realism_preset: RealismFinishPreset
  realism_strength: number
  overwrite_originals: boolean
  output_mode: BatchPackageOutputMode
  bundle_name?: string
  include_prompt_csv?: boolean
}

export interface BatchPackageProgress {
  phase: "scanning" | "packaging" | "filtering" | "finalizing" | "completed" | "cancelled" | "failed" | string
  processed: number
  total: number
  packaged: number
  filtered: number
  overwritten: number
  failed: number
  current_job_id: number | null
  current_job_theme: string
  current_file: string
}

export interface BatchPackageResult {
  status: "completed" | "cancelled" | string
  output_mode: BatchPackageOutputMode
  output_path: string
  output_name: string
  output_dir: string
  file_size: number
  total_jobs: number
  total_images: number
  packaged_images: number
  filtered_images: number
  overwritten_images: number
  failed_images: number
  csv_rows: number
  include_prompt_csv: boolean
  realism_preset: RealismFinishPreset
  realism_strength: number
  overwrite_originals: boolean
  elapsed_sec: number
  errors: string[]
}

export interface BatchPackageTaskState {
  task_id: string
  status: "running" | "completed" | "cancelled" | "failed" | string
  cancel_requested: boolean
  created_at: number
  updated_at: number
  finished_at: number | null
  request: {
    job_ids: number[]
    realism_preset: RealismFinishPreset
    realism_strength: number
    overwrite_originals: boolean
    output_mode: BatchPackageOutputMode
    bundle_name: string
    include_prompt_csv: boolean | null
  }
  progress: BatchPackageProgress
  result: BatchPackageResult | null
  error: string | null
}

export interface BatchPackageStatusResponse {
  task: BatchPackageTaskState | null
  recent: BatchPackageTaskState[]
}

export async function startBatchPackage(
  payload: BatchPackageRequest
): Promise<{ started: boolean; task: BatchPackageTaskState }> {
  return apiJson<{ started: boolean; task: BatchPackageTaskState }>(
    "/api/jobs/batch-package",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  )
}

export async function fetchBatchPackageStatus(
  taskId?: string
): Promise<BatchPackageStatusResponse> {
  const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : ""
  return apiJson<BatchPackageStatusResponse>(`/api/jobs/batch-package/status${qs}`)
}

export async function cancelBatchPackage(
  taskId: string
): Promise<{ cancelled: boolean; task: BatchPackageTaskState }> {
  return apiJson<{ cancelled: boolean; task: BatchPackageTaskState }>(
    `/api/jobs/batch-package/${encodeURIComponent(taskId)}/cancel`,
    {
      method: "POST",
    }
  )
}

export async function openBatchPackageFolder(
  taskId: string
): Promise<{ opened: boolean; path: string }> {
  return apiJson<{ opened: boolean; path: string }>(
    `/api/jobs/batch-package/${encodeURIComponent(taskId)}/open-folder`,
    {
      method: "POST",
    }
  )
}

export function getBatchPackageDownloadUrl(taskId: string): string {
  return `/api/jobs/batch-package/${encodeURIComponent(taskId)}/download`
}


