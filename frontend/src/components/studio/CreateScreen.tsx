import * as React from "react"
import {
  Sparkle,
  UploadSimple,
  Compass,
  Sliders,
  Play,
  ListChecks,
  Trash,
  CheckCircle,
  LockKey,
  ArrowsClockwise,
  FolderOpen,
  Camera,
  SunDim,
  GridFour,
  Wind,
  MagicWand,
  FileCode,
  CaretDown,
  PencilSimple,
  ArrowCounterClockwise,
  Copy,
} from "@phosphor-icons/react"
import { StudioPanel, StudioButton, StudioBadge } from "@/components/shared/StudioPrimitives"
import { BrandIcon } from "@/components/shared/BrandIcon"
import { SubjectTagsPicker } from "@/components/shared/SubjectTagsPicker"
import { ExternalAiImportDialog } from "@/components/studio/ExternalAiImportDialog"
import { ReversePromptPanel } from "@/components/studio/ReversePromptPanel"
import { ReferenceProfileEditorDialog } from "@/components/studio/ReferenceProfileEditorDialog"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import {
  CARRIER_OVERRIDE_OPTIONS,
  DEFAULT_REVERSE_PROMPT_CONFIG,
  DEFAULT_SUBJECT_FOCUS_WEIGHTS,
  EXPORT_IMAGE_FORMAT_OPTIONS,
  REALISM_MODE_OPTIONS,
  REFERENCE_ADAPTIVE_PRESET_ID,
  REFERENCE_SAFE_AXES_DEFAULTS,
  REFERENCE_STRENGTH_OPTIONS,
  SUBJECT_FOCUS_MIX_PRESETS,
  SUBJECT_FOCUS_OPTIONS,
  TAG_DOMAIN_OPTIONS,
  computeFocusQuotasPreview,
  detectEnglishSubjectZoneLabel,
  formatPicassyKeyword,
  getRecommendedRealismModeForCategory,
  getRecommendedRefModeForCategory,
  getReferenceImageUrl,
  normalizeReversePromptConfig,
  rebalanceFocusWeights,
  resolveDefaultIncludePromptCsv,
  searchTaxonomyTags,
  suggestVariationAxes,
  type TaxonomyTagHit,
  type AutoCurateReferencesPayload,
  type CaptionStylePreset,
  type AspectRatioWeights,
  type CarrierOverrideMode,
  type CdpSlotStatus,
  type CreateJobPayload,
  type EnabledAxes,
  type EnabledFixed,
  type FilenameStyle,
  type FixedElements,
  type ImageSetJob,
  type PinterestCdpStatus,
  type RealismMode,
  type ReferenceModeProfile,
  type ReferenceStrengthMode,
  type SubjectFocusMode,
  type SubjectFocusWeights,
  type JobVariationAxesPool,
  type MetadataExportMode,
  type ExportImageFormat,
  type ProviderModel,
  type ReferenceItem,
  type ReferenceMode,
  type ReversePromptConfig,
  type RunMode,
  type StudioPreset,
  type StudioSettings,
  type StudioTab,
  type SuggestAxesResponse,
} from "@/services/studioApi"
import { cn } from "@/lib/utils"

function slugifyKeywordPreview(text: string): string {
  const cleaned = text.replace(/đ/g, "d").replace(/Đ/g, "d")
  const norm = cleaned.normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  return (
    norm
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 42) || "keyword"
  )
}

export interface CreateScreenProps {
  providers: ProviderModel[]
  presets: StudioPreset[]
  captionStylePresets: CaptionStylePreset[]
  defaultCaptionPrompt: string
  aspectRatios: string[]
  metadataLanguages: string[]
  picassyCategories?: string[]
  cdpSlots?: CdpSlotStatus[]
  pinterestCdp?: PinterestCdpStatus | null
  settings: StudioSettings | null
  references: ReferenceItem[]
  recentJobs: ImageSetJob[]
  onUploadReferences: (files: File[]) => Promise<ReferenceItem[]>
  onDiscoverPinterest: (queryOrUrl: string, limit: number) => Promise<ReferenceItem[]>
  onAutoCuratePinterest?: (
    payload: AutoCurateReferencesPayload
  ) => Promise<ReferenceItem[]>
  onLaunchPinterestCdp?: (forceRestart?: boolean) => Promise<void>
  onDeleteReference: (refId: number) => Promise<void>
  onBulkDeleteReferences?: (options: {
    reference_ids?: number[]
    source_type?: "local_upload" | "pinterest"
    delete_all?: boolean
  }) => Promise<void>
  onCreateJob: (payload: CreateJobPayload) => Promise<void>
  onSelectJob: (job: ImageSetJob, tab: StudioTab) => void
  onDeleteJob: (jobId: number, deleteFiles: boolean) => Promise<void>
  onPickExportFolder: () => Promise<string | null>
  onSaveExportRoot: (dir: string) => Promise<void>
  editingJob?: ImageSetJob | null
  referenceProfiles?: Record<ReferenceStrengthMode, ReferenceModeProfile>
  factoryReferenceProfiles?: Record<ReferenceStrengthMode, ReferenceModeProfile>
  onSaveReferenceProfiles?: (
    profiles: Record<string, Partial<ReferenceModeProfile>>
  ) => Promise<void>
  onSaveEditedJob?: (
    jobId: number,
    payload: CreateJobPayload,
    startImmediately: boolean
  ) => Promise<void>
  onCancelEditingJob?: () => void
}

const RATIO_META: Record<
  string,
  { label: string; res: string; wClass: string; hClass: string }
> = {
  "1:1": { label: "Square", res: "1080×1080", wClass: "w-5", hClass: "h-5" },
  "4:5": { label: "Editorial", res: "1080×1350", wClass: "w-4", hClass: "h-5" },
  "2:3": { label: "Pin", res: "1000×1500", wClass: "w-3.5", hClass: "h-5" },
  "9:16": { label: "Vertical", res: "1080×1920", wClass: "w-3.5", hClass: "h-6" },
  "16:9": { label: "Cinema", res: "1920×1080", wClass: "w-6", hClass: "h-3.5" },
  "3:2": { label: "35mm", res: "1620×1080", wClass: "w-5", hClass: "h-3.5" },
}

function normalizeRatioWeightsTo100(
  weights: AspectRatioWeights,
  allowedRatios: string[]
): AspectRatioWeights {
  const keys = allowedRatios.filter((r) => (Number(weights[r]) || 0) > 0)
  if (keys.length === 0) return {}
  const total = keys.reduce((acc, k) => acc + Math.max(0, Number(weights[k]) || 0), 0)
  if (total <= 0) return {}
  const exact: Record<string, number> = {}
  const floored: Record<string, number> = {}
  let sumFloor = 0
  for (const k of keys) {
    exact[k] = ((Number(weights[k]) || 0) * 100) / total
    floored[k] = Math.floor(exact[k])
    sumFloor += floored[k]
  }
  const rem = 100 - sumFloor
  if (rem > 0) {
    const ranked = [...keys].sort((a, b) => exact[b] - floored[b] - (exact[a] - floored[a]))
    for (let i = 0; i < rem; i++) {
      floored[ranked[i % ranked.length]] += 1
    }
  }
  return floored
}

function distributeEqualRatioWeights(keys: string[]): AspectRatioWeights {
  if (keys.length === 0) return {}
  const base = Math.floor(100 / keys.length)
  let rem = 100 - base * keys.length
  const out: AspectRatioWeights = {}
  for (const k of keys) {
    out[k] = base + (rem > 0 ? 1 : 0)
    if (rem > 0) rem -= 1
  }
  return out
}

function computeRatioPreviewSchedule(
  count: number,
  fallbackRatio: string,
  weights: AspectRatioWeights
): string[] {
  const n = Math.max(0, Math.round(count))
  if (n === 0) return []
  const keys = Object.keys(weights).filter((k) => (weights[k] || 0) > 0)
  if (keys.length <= 1) return Array(n).fill(keys[0] || fallbackRatio)
  const norm = normalizeRatioWeightsTo100(weights, keys)
  const quotas: Record<string, number> = {}
  const exact: Record<string, number> = {}
  let sumQ = 0
  for (const k of keys) {
    exact[k] = ((norm[k] || 0) * n) / 100
    quotas[k] = Math.floor(exact[k])
    sumQ += quotas[k]
  }
  const rem = n - sumQ
  if (rem > 0) {
    const ranked = [...keys].sort((a, b) => exact[b] - quotas[b] - (exact[a] - quotas[a]))
    for (let i = 0; i < rem; i++) quotas[ranked[i % ranked.length]] += 1
  }
  const active = keys.filter((k) => quotas[k] > 0).sort((a, b) => quotas[b] - quotas[a] || (norm[b] || 0) - (norm[a] || 0))
  const placed: Record<string, number> = {}
  for (const k of active) placed[k] = 0
  const out: string[] = []
  for (let i = 0; i < n; i++) {
    let best = active[0]
    let bestScore = -1e9
    for (const k of active) {
      const score = (quotas[k] * (i + 1)) / n - placed[k]
      if (score > bestScore + 1e-9) {
        bestScore = score
        best = k
      }
    }
    out.push(best)
    placed[best] += 1
  }
  return out
}

const DEFAULT_CREATE_CATEGORIES = [
  "AI Prompts",
  "Anime",
  "Art",
  "Fashions",
  "Nail",
  "Photography Topics",
  "Posters & Visuals",
  "Tattoos",
  "Wallpaper",
]

export function CreateScreen({
  providers,
  presets,
  captionStylePresets,
  defaultCaptionPrompt,
  aspectRatios,
  metadataLanguages,
  picassyCategories = DEFAULT_CREATE_CATEGORIES,
  cdpSlots = [],
  pinterestCdp = null,
  settings,
  references,
  recentJobs,
  onUploadReferences,
  onDiscoverPinterest,
  onAutoCuratePinterest,
  onLaunchPinterestCdp,
  onDeleteReference,
  onBulkDeleteReferences,
  onCreateJob,
  onSelectJob,
  onDeleteJob,
  onPickExportFolder,
  onSaveExportRoot,
  editingJob = null,
  referenceProfiles,
  factoryReferenceProfiles,
  onSaveReferenceProfiles,
  onSaveEditedJob,
  onCancelEditingJob,
}: CreateScreenProps) {
  const categoryOptions =
    picassyCategories.length > 0 ? picassyCategories : DEFAULT_CREATE_CATEGORIES
  const initialBlankCategory =
    categoryOptions.find((c) => c.toLowerCase() === "art") ||
    categoryOptions.find((c) => c.toLowerCase() !== "ai prompts") ||
    categoryOptions[0] ||
    "Art"
  const [theme, setTheme] = React.useState("")
  const [primaryTag, setPrimaryTag] = React.useState("")
  const [primaryTagHits, setPrimaryTagHits] = React.useState<TaxonomyTagHit[]>([])
  const [primaryTagSuggestOpen, setPrimaryTagSuggestOpen] = React.useState(false)
  const [subjectTags, setSubjectTags] = React.useState<string[]>([])
  const [tagDomain, setTagDomain] = React.useState<string>("auto")
  const [autoMapTags, setAutoMapTags] = React.useState<boolean>(
    () => settings?.tag_mapping_enabled ?? true
  )
  const restoredAutoMapRef = React.useRef(false)
  const primaryTagManualRef = React.useRef(false)
  const refModeManualRef = React.useRef(false)
  const realismManualRef = React.useRef(false)
  const restoredIncludePromptRef = React.useRef(false)
  const [category, setCategory] = React.useState<string>(initialBlankCategory)
  const categoryRef = React.useRef<string>(initialBlankCategory)
  categoryRef.current = category
  const [includePromptCsv, setIncludePromptCsv] = React.useState<boolean>(() =>
    resolveDefaultIncludePromptCsv(
      initialBlankCategory,
      settings?.default_include_prompt_policy,
      settings?.prompt_csv_categories
    )
  )
  const [realismMode, setRealismMode] = React.useState<RealismMode>(
    getRecommendedRealismModeForCategory(initialBlankCategory)
  )
  const [subjectFocus, setSubjectFocus] =
    React.useState<SubjectFocusMode>("balanced")
  const [subjectFocusWeights, setSubjectFocusWeights] =
    React.useState<SubjectFocusWeights>({ ...DEFAULT_SUBJECT_FOCUS_WEIGHTS })
  const [filenameStyle, setFilenameStyle] = React.useState<FilenameStyle>(
    settings?.default_filename_style || "picassy_slug"
  )
  const [preferredCdpSlot, setPreferredCdpSlot] = React.useState<number>(0)
  const [basePrompt, setBasePrompt] = React.useState("")
  const [referenceMode, setReferenceMode] = React.useState<ReferenceMode>("prompt_only")
  const [referenceStrength, setReferenceStrength] =
    React.useState<ReferenceStrengthMode>("balanced")
  const [carrierOverride, setCarrierOverride] =
    React.useState<CarrierOverrideMode>("auto")
  const [reverseConfig, setReverseConfig] =
    React.useState<ReversePromptConfig>({
      ...DEFAULT_REVERSE_PROMPT_CONFIG,
      mutation_levels: { ...DEFAULT_REVERSE_PROMPT_CONFIG.mutation_levels },
    })
  const [refPickerTab, setRefPickerTab] = React.useState<
    "all" | "local_upload" | "pinterest"
  >("all")
  const [editingProfileModeId, setEditingProfileModeId] =
    React.useState<ReferenceStrengthMode | null>(null)
  const [preflightOpen, setPreflightOpen] = React.useState(false)
  const [deletingRefBusy, setDeletingRefBusy] = React.useState(false)
  const [runMode, setRunMode] = React.useState<RunMode>("fixed")
  const [targetCount, setTargetCount] = React.useState<number>(
    settings?.default_target_count || 6
  )
  const [batchSize, setBatchSize] = React.useState<number>(
    settings?.default_batch_size || 4
  )
  const [sessionCap, setSessionCap] = React.useState<number>(
    settings?.default_session_cap || 20
  )
  const [cycleReferences, setCycleReferences] = React.useState(true)
  const [aspectRatio, setAspectRatio] = React.useState<string>(
    settings?.default_aspect_ratio || "1:1"
  )
  const [multiRatioEnabled, setMultiRatioEnabled] = React.useState<boolean>(false)
  const [aspectRatioWeights, setAspectRatioWeights] = React.useState<AspectRatioWeights>({})
  const [ratioWeightDrafts, setRatioWeightDrafts] = React.useState<Record<string, string>>({})
  const [metadataLanguage, setMetadataLanguage] = React.useState<string>(
    settings?.default_metadata_language || "English"
  )
  const [metadataExportMode, setMetadataExportMode] =
    React.useState<MetadataExportMode>(
      settings?.default_metadata_export_mode || "csv"
    )
  const [exportImageFormat, setExportImageFormat] =
    React.useState<ExportImageFormat>(
      settings?.export_image_format || "original"
    )
  const [captionPrompt, setCaptionPrompt] = React.useState<string>(
    settings?.default_caption_prompt || defaultCaptionPrompt
  )
  const [useAiCaptionPrompt, setUseAiCaptionPrompt] = React.useState<boolean>(
    settings?.use_ai_caption_prompt ?? true
  )
  const [optimizePromptEnglish, setOptimizePromptEnglish] = React.useState<boolean>(
    settings?.optimize_prompt_english ?? true
  )
  const [selectedModel, setSelectedModel] = React.useState<string>(
    settings?.default_model || "chrome-cdp/gemini"
  )
  const [exportRootDir, setExportRootDir] = React.useState<string>(
    settings?.export_root_dir || ""
  )

  const hasHydratedSettingsRef = React.useRef(Boolean(settings))

  React.useEffect(() => {
    if (!settings) return
    if (!hasHydratedSettingsRef.current) {
      hasHydratedSettingsRef.current = true
      if (settings.default_target_count) setTargetCount(settings.default_target_count)
      if (settings.default_batch_size) setBatchSize(settings.default_batch_size)
      if (settings.default_session_cap) setSessionCap(settings.default_session_cap)
      if (settings.default_aspect_ratio) setAspectRatio(settings.default_aspect_ratio)
      if (settings.default_metadata_language) {
        setMetadataLanguage(settings.default_metadata_language)
      }
      if (settings.default_metadata_export_mode) {
        setMetadataExportMode(settings.default_metadata_export_mode)
      }
      if (!restoredIncludePromptRef.current && !editingJob) {
        setIncludePromptCsv(
          resolveDefaultIncludePromptCsv(
            categoryRef.current,
            settings.default_include_prompt_policy,
            settings.prompt_csv_categories
          )
        )
      }
      if (
        !restoredAutoMapRef.current &&
        !editingJob &&
        typeof settings.tag_mapping_enabled === "boolean"
      ) {
        setAutoMapTags(settings.tag_mapping_enabled)
      }
      if (settings.default_filename_style) {
        setFilenameStyle(settings.default_filename_style)
      }
      if (settings.export_image_format) {
        setExportImageFormat(settings.export_image_format)
      }
      if (settings.default_caption_prompt) {
        setCaptionPrompt(settings.default_caption_prompt)
      }
      if (typeof settings.use_ai_caption_prompt === "boolean") {
        setUseAiCaptionPrompt(settings.use_ai_caption_prompt)
      }
      if (typeof settings.optimize_prompt_english === "boolean") {
        setOptimizePromptEnglish(settings.optimize_prompt_english)
      }
      if (settings.default_model) setSelectedModel(settings.default_model)
      if (settings.export_root_dir) setExportRootDir(settings.export_root_dir)
      return
    }
    if (settings.export_root_dir && !exportRootDir) {
      setExportRootDir(settings.export_root_dir)
    }
  }, [settings, exportRootDir])

  const [selectedPresetId, setSelectedPresetId] = React.useState<string>(
    presets[0]?.id || "auto_universal"
  )
  // When using Reference images, Preset is OFF by default so mixed inputs (paper vs skin) aren't forced into 3D photography presets
  const [usePresetInRef, setUsePresetInRef] = React.useState<boolean>(false)
  const [lastManualPresetId, setLastManualPresetId] = React.useState<string>(
    presets[0]?.id || "auto_universal"
  )
  const [fixedElements, setFixedElements] = React.useState<FixedElements>({
    subject: "",
    style: presets[0]?.fixed_elements?.style || "",
    color_palette: presets[0]?.fixed_elements?.color_palette || "",
    brand_mood: presets[0]?.fixed_elements?.brand_mood || "",
  })
  const [enabledFixed, setEnabledFixed] = React.useState<EnabledFixed>({
    subject: true,
    style: true,
    color_palette: true,
    brand_mood: true,
  })
  const [axesText, setAxesText] = React.useState({
    camera_angles: (presets[0]?.variation_axes?.camera_angles || []).join("\n"),
    lighting: (presets[0]?.variation_axes?.lighting || []).join("\n"),
    compositions: (presets[0]?.variation_axes?.compositions || []).join("\n"),
    atmospheres: (presets[0]?.variation_axes?.atmospheres || []).join("\n"),
    color_palettes: (presets[0]?.variation_axes?.color_palettes || []).join("\n"),
    surface_mediums: (presets[0]?.variation_axes?.surface_mediums || []).join("\n"),
    custom_axis: (presets[0]?.variation_axes?.custom_axis || []).join("\n"),
    custom_axis_2: (presets[0]?.variation_axes?.custom_axis_2 || []).join("\n"),
  })
  const [customAxisLabel, setCustomAxisLabel] = React.useState<string>(
    presets[0]?.variation_axes?.custom_axis_label || "Custom Variation Axis"
  )
  const [customAxis2Label, setCustomAxis2Label] = React.useState<string>(
    presets[0]?.variation_axes?.custom_axis_2_label || "Custom Variation Axis 2"
  )
  const [enabledAxes, setEnabledAxes] = React.useState<EnabledAxes>({
    camera_angles: presets[0]?.variation_axes?.enabled_axes?.camera_angles ?? true,
    compositions: presets[0]?.variation_axes?.enabled_axes?.compositions ?? true,
    lighting: presets[0]?.variation_axes?.enabled_axes?.lighting ?? true,
    atmospheres: presets[0]?.variation_axes?.enabled_axes?.atmospheres ?? true,
    color_palettes: presets[0]?.variation_axes?.enabled_axes?.color_palettes ?? false,
    surface_mediums: presets[0]?.variation_axes?.enabled_axes?.surface_mediums ?? false,
    custom_axis: presets[0]?.variation_axes?.enabled_axes?.custom_axis ?? false,
    custom_axis_2: presets[0]?.variation_axes?.enabled_axes?.custom_axis_2 ?? false,
  })

  const [selectedRefIds, setSelectedRefIds] = React.useState<number[]>([])
  const [pinterestQuery, setPinterestQuery] = React.useState("")
  const [pinterestLimit, setPinterestLimit] = React.useState(10)
  const [pinterestLimitDraft, setPinterestLimitDraft] = React.useState("10")
  const [uploading, setUploading] = React.useState(false)
  const [dragActive, setDragActive] = React.useState(false)
  const [discovering, setDiscovering] = React.useState(false)
  const [autoCurating, setAutoCurating] = React.useState(false)
  const [launchingPinCdp, setLaunchingPinCdp] = React.useState(false)
  const [submitting, setSubmitting] = React.useState(false)
  const [showAxesConfig, setShowAxesConfig] = React.useState(false)
  const [showShotPreview, setShowShotPreview] = React.useState(false)
  const [showCaptionEditor, setShowCaptionEditor] = React.useState(false)
  const [showImportDialog, setShowImportDialog] = React.useState(false)
  const [suggestingAxes, setSuggestingAxes] = React.useState(false)
  const [aiSuggestSource, setAiSuggestSource] = React.useState<string | null>(null)
  const [suggestError, setSuggestError] = React.useState<string | null>(null)

  const fileInputRef = React.useRef<HTMLInputElement | null>(null)

  const currentModelInfo = React.useMemo(
    () => providers.find((p) => p.id === selectedModel) || providers[0],
    [providers, selectedModel]
  )

  const supportedRatios =
    currentModelInfo?.supported_aspect_ratios || aspectRatios

  const supportedImageFormats =
    (currentModelInfo?.supported_formats as ExportImageFormat[] | undefined) || [
      "original",
      "png",
      "jpg",
      "webp",
    ]

  const applyReferenceAdaptiveDefaults = React.useCallback(
    (modeOverride?: ReferenceStrengthMode) => {
      const targetMode = modeOverride || referenceStrength
      const prof = referenceProfiles?.[targetMode]
      setSelectedPresetId(REFERENCE_ADAPTIVE_PRESET_ID)
      setAiSuggestSource(null)
      setSuggestError(null)
      setFixedElements({
        subject: "",
        style: "",
        color_palette: "",
        brand_mood: "",
      })
      setEnabledFixed({
        subject: false,
        style: false,
        color_palette: false,
        brand_mood: false,
      })
      setAxesText((prev) => ({
        ...prev,
        camera_angles: REFERENCE_SAFE_AXES_DEFAULTS.camera_angles.join("\n"),
        lighting: (prof?.lighting || REFERENCE_SAFE_AXES_DEFAULTS.lighting).join("\n"),
        compositions: (
          prof?.compositions || REFERENCE_SAFE_AXES_DEFAULTS.compositions
        ).join("\n"),
        atmospheres: REFERENCE_SAFE_AXES_DEFAULTS.atmospheres.join("\n"),
        custom_axis: (
          prof?.custom_axis || REFERENCE_SAFE_AXES_DEFAULTS.custom_axis
        ).join("\n"),
      }))
      setCustomAxisLabel(
        prof?.custom_axis_label || REFERENCE_SAFE_AXES_DEFAULTS.custom_axis_label
      )
      setEnabledAxes({
        camera_angles: false,
        compositions: true,
        lighting: true,
        atmospheres: false,
        color_palettes: false,
        surface_mediums: false,
        custom_axis: true,
        custom_axis_2: false,
      })
    },
    [referenceProfiles, referenceStrength]
  )

  const handleSelectReferenceStrength = (nextStrength: ReferenceStrengthMode) => {
    refModeManualRef.current = true
    setReferenceStrength(nextStrength)
    if (
      referenceMode !== "prompt_only" &&
      (!usePresetInRef || selectedPresetId === REFERENCE_ADAPTIVE_PRESET_ID)
    ) {
      applyReferenceAdaptiveDefaults(nextStrength)
    }
  }

  // Hydrate full setup when stepping back from Plan/Run to edit an existing Job
  React.useEffect(() => {
    if (!editingJob) return
    setTheme(editingJob.theme || "")
    setPrimaryTag(editingJob.primary_tag || editingJob.theme || "")
    setSubjectTags(editingJob.subject_tags || [])
    setTagDomain(editingJob.tag_domain || "auto")
    restoredAutoMapRef.current = true
    setAutoMapTags(
      editingJob.auto_map_tags ?? settings?.tag_mapping_enabled ?? true
    )
    primaryTagManualRef.current = true
    refModeManualRef.current = true
    realismManualRef.current = true
    const nextCat = editingJob.category || categoryOptions[0] || "Art"
    setCategory(nextCat)
    setRealismMode(
      (editingJob.realism_mode as RealismMode) ||
        getRecommendedRealismModeForCategory(nextCat)
    )
    setSubjectFocus(
      (editingJob.subject_focus as SubjectFocusMode) || "balanced"
    )
    setSubjectFocusWeights(
      editingJob.subject_focus_weights || { ...DEFAULT_SUBJECT_FOCUS_WEIGHTS }
    )
    setFilenameStyle((editingJob.filename_style as FilenameStyle) || "picassy_slug")
    setPreferredCdpSlot(Number(editingJob.preferred_cdp_slot || 0))
    setBasePrompt(editingJob.base_prompt || "")
    setReferenceMode(editingJob.reference_mode || "prompt_only")
    setReferenceStrength(
      (editingJob.reference_strength as ReferenceStrengthMode) || "balanced"
    )
    setCarrierOverride(
      (editingJob.carrier_override as CarrierOverrideMode) || "auto"
    )
    if (editingJob.reverse_prompt_config) {
      setReverseConfig(normalizeReversePromptConfig(editingJob.reverse_prompt_config))
    }
    setSelectedRefIds(editingJob.reference_ids || [])
    setRunMode(editingJob.run_mode || "fixed")
    setTargetCount(editingJob.target_count || 6)
    setBatchSize(editingJob.batch_size || 4)
    setSessionCap(editingJob.session_cap || 20)
    setCycleReferences(Boolean(editingJob.cycle_references))
    setAspectRatio(editingJob.aspect_ratio || "1:1")
    const editRW = editingJob.aspect_ratio_weights || {}
    const hasEditMix = Object.keys(editRW).length > 1
    setMultiRatioEnabled(hasEditMix)
    setAspectRatioWeights(hasEditMix ? editRW : {})
    setRatioWeightDrafts({})
    setMetadataLanguage(editingJob.metadata_language || "English")
    setMetadataExportMode(editingJob.metadata_export_mode || "csv")
    restoredIncludePromptRef.current = true
    setIncludePromptCsv(
      editingJob.include_prompt_csv ??
        resolveDefaultIncludePromptCsv(
          nextCat,
          settings?.default_include_prompt_policy,
          settings?.prompt_csv_categories
        )
    )
    setExportImageFormat(
      (editingJob.export_image_format as ExportImageFormat) || "original"
    )
    setCaptionPrompt(editingJob.caption_prompt || defaultCaptionPrompt)
    setUseAiCaptionPrompt(Boolean(editingJob.use_ai_caption_prompt))
    setOptimizePromptEnglish(Boolean(editingJob.optimize_prompt_english))
    setSelectedModel(editingJob.model || "chrome-cdp/gemini")
    const pId = editingJob.preset_id || "auto_universal"
    setSelectedPresetId(pId)
    setUsePresetInRef(
      editingJob.reference_mode !== "prompt_only" &&
        pId !== REFERENCE_ADAPTIVE_PRESET_ID
    )
    setFixedElements({
      subject: editingJob.fixed_elements?.subject || "",
      style: editingJob.fixed_elements?.style || "",
      color_palette: editingJob.fixed_elements?.color_palette || "",
      brand_mood: editingJob.fixed_elements?.brand_mood || "",
    })
    setEnabledFixed({
      subject: editingJob.fixed_elements?.enabled_fixed?.subject ?? true,
      style: editingJob.fixed_elements?.enabled_fixed?.style ?? true,
      color_palette: editingJob.fixed_elements?.enabled_fixed?.color_palette ?? true,
      brand_mood: editingJob.fixed_elements?.enabled_fixed?.brand_mood ?? true,
    })
    setAxesText({
      camera_angles: (editingJob.variation_axes?.camera_angles || []).join("\n"),
      lighting: (editingJob.variation_axes?.lighting || []).join("\n"),
      compositions: (editingJob.variation_axes?.compositions || []).join("\n"),
      atmospheres: (editingJob.variation_axes?.atmospheres || []).join("\n"),
      color_palettes: (editingJob.variation_axes?.color_palettes || []).join("\n"),
      surface_mediums: (editingJob.variation_axes?.surface_mediums || []).join("\n"),
      custom_axis: (editingJob.variation_axes?.custom_axis || []).join("\n"),
      custom_axis_2: (editingJob.variation_axes?.custom_axis_2 || []).join("\n"),
    })
    setCustomAxisLabel(
      editingJob.variation_axes?.custom_axis_label || "Custom Variation Axis"
    )
    setCustomAxis2Label(
      editingJob.variation_axes?.custom_axis_2_label || "Custom Variation Axis 2"
    )
    setEnabledAxes({
      camera_angles: editingJob.variation_axes?.enabled_axes?.camera_angles ?? true,
      compositions: editingJob.variation_axes?.enabled_axes?.compositions ?? true,
      lighting: editingJob.variation_axes?.enabled_axes?.lighting ?? true,
      atmospheres: editingJob.variation_axes?.enabled_axes?.atmospheres ?? true,
      color_palettes:
        editingJob.variation_axes?.enabled_axes?.color_palettes ??
        Boolean(editingJob.variation_axes?.color_palettes?.length),
      surface_mediums:
        editingJob.variation_axes?.enabled_axes?.surface_mediums ??
        Boolean(editingJob.variation_axes?.surface_mediums?.length),
      custom_axis:
        editingJob.variation_axes?.enabled_axes?.custom_axis ??
        Boolean(editingJob.variation_axes?.custom_axis?.length),
      custom_axis_2:
        editingJob.variation_axes?.enabled_axes?.custom_axis_2 ??
        Boolean(editingJob.variation_axes?.custom_axis_2?.length),
    })
  }, [editingJob?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Persist unsaved Create form draft in sessionStorage so switching tabs never loses work
  const restoredDraftRef = React.useRef(false)
  React.useEffect(() => {
    if (editingJob || restoredDraftRef.current) return
    restoredDraftRef.current = true
    try {
      const raw = sessionStorage.getItem("studio_create_draft_v2")
      if (!raw) return
      const d = JSON.parse(raw)
      if (d.theme) setTheme(d.theme)
      if (d.primaryTag) {
        setPrimaryTag(d.primaryTag)
        primaryTagManualRef.current = true
      }
      if (Array.isArray(d.subjectTags)) setSubjectTags(d.subjectTags)
      if (typeof d.tagDomain === "string" && d.tagDomain) setTagDomain(d.tagDomain)
      if (typeof d.autoMapTags === "boolean") {
        restoredAutoMapRef.current = true
        setAutoMapTags(d.autoMapTags)
      }
      if (d.category) setCategory(d.category)
      if (d.realismMode) {
        setRealismMode(d.realismMode)
        realismManualRef.current = true
      } else if (d.category) {
        setRealismMode(getRecommendedRealismModeForCategory(d.category))
      }
      if (d.subjectFocus) setSubjectFocus(d.subjectFocus)
      if (d.subjectFocusWeights) setSubjectFocusWeights(d.subjectFocusWeights)
      if (typeof d.includePromptCsv === "boolean") {
        restoredIncludePromptRef.current = true
        setIncludePromptCsv(d.includePromptCsv)
      } else if (d.category) {
        setIncludePromptCsv(
          resolveDefaultIncludePromptCsv(
            d.category,
            settings?.default_include_prompt_policy,
            settings?.prompt_csv_categories
          )
        )
      }
      if (typeof d.basePrompt === "string") setBasePrompt(d.basePrompt)
      if (d.referenceMode) setReferenceMode(d.referenceMode)
      if (d.referenceStrength) {
        setReferenceStrength(d.referenceStrength)
        refModeManualRef.current = true
      }
      if (d.carrierOverride) setCarrierOverride(d.carrierOverride)
      if (Array.isArray(d.selectedRefIds)) setSelectedRefIds(d.selectedRefIds)
      if (d.pinterestLimit && Number(d.pinterestLimit) >= 1) {
        const pl = Math.max(1, Math.round(Number(d.pinterestLimit)))
        setPinterestLimit(pl)
        setPinterestLimitDraft(String(pl))
      }
      if (d.aspectRatio) setAspectRatio(d.aspectRatio)
      if (typeof d.multiRatioEnabled === "boolean") setMultiRatioEnabled(d.multiRatioEnabled)
      if (d.aspectRatioWeights && typeof d.aspectRatioWeights === "object") {
        setAspectRatioWeights(d.aspectRatioWeights)
      }
      if (d.targetCount) setTargetCount(Number(d.targetCount) || 6)
      if (d.runMode) setRunMode(d.runMode)
      if (d.batchSize) setBatchSize(Number(d.batchSize) || 4)
      if (d.sessionCap) setSessionCap(Number(d.sessionCap) || 20)
      if (typeof d.cycleReferences === "boolean") setCycleReferences(d.cycleReferences)
      if (typeof d.preferredCdpSlot === "number") setPreferredCdpSlot(d.preferredCdpSlot)
      if (d.selectedModel) setSelectedModel(d.selectedModel)
      if (d.metadataLanguage) setMetadataLanguage(d.metadataLanguage)
      if (d.metadataExportMode) setMetadataExportMode(d.metadataExportMode)
      if (d.exportImageFormat) setExportImageFormat(d.exportImageFormat)
      if (d.filenameStyle) setFilenameStyle(d.filenameStyle)
      if (typeof d.captionPrompt === "string" && d.captionPrompt) setCaptionPrompt(d.captionPrompt)
      if (typeof d.useAiCaptionPrompt === "boolean") setUseAiCaptionPrompt(d.useAiCaptionPrompt)
      if (typeof d.optimizePromptEnglish === "boolean") setOptimizePromptEnglish(d.optimizePromptEnglish)
      if (d.selectedPresetId) setSelectedPresetId(d.selectedPresetId)
      if (typeof d.usePresetInRef === "boolean") setUsePresetInRef(d.usePresetInRef)
      if (d.fixedElements) setFixedElements(d.fixedElements)
      if (d.enabledFixed) setEnabledFixed(d.enabledFixed)
      if (d.axesText) setAxesText((prev) => ({ ...prev, ...d.axesText }))
      if (d.customAxisLabel) setCustomAxisLabel(d.customAxisLabel)
      if (d.enabledAxes) setEnabledAxes((prev) => ({ ...prev, ...d.enabledAxes }))
    } catch {
      // ignore invalid session draft
    }
  }, [editingJob]) // eslint-disable-line react-hooks/exhaustive-deps

  React.useEffect(() => {
    if (editingJob) return
    try {
      sessionStorage.setItem(
        "studio_create_draft_v2",
        JSON.stringify({
          theme, primaryTag, subjectTags, tagDomain, autoMapTags, category, realismMode, subjectFocus, subjectFocusWeights,
          includePromptCsv, basePrompt, referenceMode, referenceStrength, carrierOverride,
          selectedRefIds, pinterestLimit, aspectRatio, multiRatioEnabled, aspectRatioWeights, targetCount, runMode, batchSize, sessionCap,
          cycleReferences, preferredCdpSlot, selectedModel, metadataLanguage,
          metadataExportMode, exportImageFormat, filenameStyle, captionPrompt,
          useAiCaptionPrompt, optimizePromptEnglish, selectedPresetId, usePresetInRef,
          fixedElements, enabledFixed, axesText, customAxisLabel, enabledAxes,
        })
      )
    } catch {
      // ignore quota error
    }
  }, [
    editingJob, theme, primaryTag, subjectTags, tagDomain, autoMapTags, category, realismMode, subjectFocus, subjectFocusWeights,
    includePromptCsv, basePrompt, referenceMode, referenceStrength, carrierOverride,
    selectedRefIds, pinterestLimit, aspectRatio, multiRatioEnabled, aspectRatioWeights, targetCount, runMode, batchSize, sessionCap,
    cycleReferences, preferredCdpSlot, selectedModel, metadataLanguage, metadataExportMode,
    exportImageFormat, filenameStyle, captionPrompt, useAiCaptionPrompt, optimizePromptEnglish,
    selectedPresetId, usePresetInRef, fixedElements, enabledFixed, axesText, customAxisLabel,
    enabledAxes,
  ])

  const handleApplyPreset = (presetId: string) => {
    setSelectedPresetId(presetId)
    if (presetId !== REFERENCE_ADAPTIVE_PRESET_ID && presetId !== "ai_custom") {
      setLastManualPresetId(presetId)
    }
    if (referenceMode !== "prompt_only" && presetId !== REFERENCE_ADAPTIVE_PRESET_ID) {
      setUsePresetInRef(true)
    }
    setAiSuggestSource(null)
    setSuggestError(null)
    const found = presets.find((p) => p.id === presetId)
    if (found) {
      setFixedElements({
        subject: fixedElements.subject || found.fixed_elements.subject || "",
        style: found.fixed_elements.style || "",
        color_palette: found.fixed_elements.color_palette || "",
        brand_mood: found.fixed_elements.brand_mood || "",
      })
      setEnabledFixed({
        subject: found.fixed_elements.enabled_fixed?.subject ?? true,
        style: found.fixed_elements.enabled_fixed?.style ?? true,
        color_palette: found.fixed_elements.enabled_fixed?.color_palette ?? true,
        brand_mood: found.fixed_elements.enabled_fixed?.brand_mood ?? true,
      })
      setAxesText({
        camera_angles: (found.variation_axes.camera_angles || []).join("\n"),
        lighting: (found.variation_axes.lighting || []).join("\n"),
        compositions: (found.variation_axes.compositions || []).join("\n"),
        atmospheres: (found.variation_axes.atmospheres || []).join("\n"),
        color_palettes: (found.variation_axes.color_palettes || []).join("\n"),
        surface_mediums: (found.variation_axes.surface_mediums || []).join("\n"),
        custom_axis: (found.variation_axes.custom_axis || []).join("\n"),
        custom_axis_2: (found.variation_axes.custom_axis_2 || []).join("\n"),
      })
      setCustomAxisLabel(found.variation_axes.custom_axis_label || "Custom Variation Axis")
      setCustomAxis2Label(found.variation_axes.custom_axis_2_label || "Custom Variation Axis 2")
      setEnabledAxes({
        camera_angles: found.variation_axes.enabled_axes?.camera_angles ?? true,
        compositions: found.variation_axes.enabled_axes?.compositions ?? true,
        lighting: found.variation_axes.enabled_axes?.lighting ?? true,
        atmospheres: found.variation_axes.enabled_axes?.atmospheres ?? true,
        color_palettes:
          found.variation_axes.enabled_axes?.color_palettes ??
          Boolean(found.variation_axes.color_palettes?.length),
        surface_mediums:
          found.variation_axes.enabled_axes?.surface_mediums ??
          Boolean(found.variation_axes.surface_mediums?.length),
        custom_axis:
          found.variation_axes.enabled_axes?.custom_axis ??
          Boolean(found.variation_axes.custom_axis?.length),
        custom_axis_2:
          found.variation_axes.enabled_axes?.custom_axis_2 ??
          Boolean(found.variation_axes.custom_axis_2?.length),
      })
    }
  }

  const handleSwitchReferenceMode = (nextMode: ReferenceMode) => {
    setReferenceMode(nextMode)
    if (nextMode !== "prompt_only") {
      if (!usePresetInRef) {
        applyReferenceAdaptiveDefaults()
      }
    } else if (selectedPresetId === REFERENCE_ADAPTIVE_PRESET_ID) {
      handleApplyPreset(lastManualPresetId || presets[0]?.id || "auto_universal")
    }
  }

  const handleTogglePresetInRef = (checked: boolean) => {
    setUsePresetInRef(checked)
    if (checked) {
      handleApplyPreset(lastManualPresetId || presets[0]?.id || "auto_universal")
    } else {
      applyReferenceAdaptiveDefaults()
    }
  }

  const applyAxesSuggestionResult = (
    res: SuggestAxesResponse,
    applyMetaFields = false
  ) => {
    setSelectedPresetId("ai_custom")
    if (referenceMode !== "prompt_only") {
      setUsePresetInRef(true)
    }
    setAiSuggestSource(res.source_label)
    if (applyMetaFields) {
      if (res.theme) {
        setTheme(res.theme)
        if (!primaryTagManualRef.current) {
          setPrimaryTag(formatPicassyKeyword(res.theme))
        }
      }
      if (res.base_prompt) setBasePrompt(res.base_prompt)
      if (res.aspect_ratio && supportedRatios.includes(res.aspect_ratio)) {
        setAspectRatio(res.aspect_ratio)
      }
      if (res.reference_strength) {
        setReferenceStrength(res.reference_strength)
      }
      if (res.realism_mode) {
        setRealismMode(res.realism_mode)
        realismManualRef.current = true
      }
    }
    setFixedElements({
      subject: res.fixed_elements?.subject || theme.trim(),
      style: res.fixed_elements?.style || "",
      color_palette: res.fixed_elements?.color_palette || "",
      brand_mood: res.fixed_elements?.brand_mood || "",
    })
    if (res.fixed_elements?.enabled_fixed) {
      setEnabledFixed({
        subject: res.fixed_elements.enabled_fixed.subject ?? true,
        style: res.fixed_elements.enabled_fixed.style ?? true,
        color_palette: res.fixed_elements.enabled_fixed.color_palette ?? true,
        brand_mood: res.fixed_elements.enabled_fixed.brand_mood ?? true,
      })
    }
    setAxesText({
      camera_angles: (res.variation_axes?.camera_angles || []).join("\n"),
      lighting: (res.variation_axes?.lighting || []).join("\n"),
      compositions: (res.variation_axes?.compositions || []).join("\n"),
      atmospheres: (res.variation_axes?.atmospheres || []).join("\n"),
      color_palettes: (res.variation_axes?.color_palettes || []).join("\n"),
      surface_mediums: (res.variation_axes?.surface_mediums || []).join("\n"),
      custom_axis: (res.variation_axes?.custom_axis || []).join("\n"),
      custom_axis_2: (res.variation_axes?.custom_axis_2 || []).join("\n"),
    })
    if (res.variation_axes?.custom_axis_label) {
      setCustomAxisLabel(res.variation_axes.custom_axis_label)
    }
    if (res.variation_axes?.custom_axis_2_label) {
      setCustomAxis2Label(res.variation_axes.custom_axis_2_label)
    }
    const ea = res.variation_axes?.enabled_axes
    setEnabledAxes({
      camera_angles: ea?.camera_angles ?? true,
      compositions: ea?.compositions ?? true,
      lighting: ea?.lighting ?? true,
      atmospheres: ea?.atmospheres ?? true,
      color_palettes:
        ea?.color_palettes ?? Boolean(res.variation_axes?.color_palettes?.length),
      surface_mediums:
        ea?.surface_mediums ?? Boolean(res.variation_axes?.surface_mediums?.length),
      custom_axis: ea?.custom_axis ?? Boolean(res.variation_axes?.custom_axis?.length),
      custom_axis_2:
        ea?.custom_axis_2 ?? Boolean(res.variation_axes?.custom_axis_2?.length),
    })
    setShowAxesConfig(true)
  }

  const handleSuggestAxes = async () => {
    if (!theme.trim()) {
      setSuggestError("Enter a theme above first so AI can tailor the variation axes.")
      return
    }
    setSuggestingAxes(true)
    setSuggestError(null)
    try {
      const res = await suggestVariationAxes({
        theme: theme.trim(),
        base_prompt: basePrompt.trim(),
        model: selectedModel,
        reference_ids: referenceMode === "prompt_only" ? [] : selectedRefIds,
        use_browser_turn: true,
        category: category.trim(),
        realism_mode: realismMode,
      })
      applyAxesSuggestionResult(res, false)
    } catch (err) {
      setSuggestError(
        err instanceof Error ? err.message : "Could not generate AI axes suggestion."
      )
    } finally {
      setSuggestingAxes(false)
    }
  }

  const handleFilesUpload = async (files: File[]) => {
    if (!files.length) return
    setUploading(true)
    try {
      const uploaded = await onUploadReferences(files)
      setSelectedRefIds((prev) => [
        ...prev,
        ...uploaded.map((r) => r.id).filter((id) => !prev.includes(id)),
      ])
    } finally {
      setUploading(false)
      if (fileInputRef.current) fileInputRef.current.value = ""
    }
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    await handleFilesUpload(Array.from(e.target.files || []))
  }

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragActive(false)
    const dropped = Array.from(e.dataTransfer.files || []).filter((f) =>
      f.type.startsWith("image/")
    )
    await handleFilesUpload(dropped)
  }

  const handlePinterestDiscover = async () => {
    const q = pinterestQuery.trim() || theme.trim()
    if (!q) return
    setDiscovering(true)
    try {
      const discovered = await onDiscoverPinterest(q, pinterestLimit)
      setSelectedRefIds((prev) => [
        ...prev,
        ...discovered.map((r) => r.id).filter((id) => !prev.includes(id)),
      ])
    } finally {
      setDiscovering(false)
    }
  }

  const handlePinterestAutoCurate = async () => {
    if (!onAutoCuratePinterest) return
    const q = pinterestQuery.trim() || theme.trim()
    if (!q) return
    setAutoCurating(true)
    try {
      const curated = await onAutoCuratePinterest({
        query_or_url: q,
        theme: theme.trim(),
        category: category.trim(),
        limit: pinterestLimit,
        curate: true,
        reuse_local_pool: Boolean(reverseConfig.auto_discover_reuse_local),
      })
      if (curated.length > 0) {
        setSelectedRefIds((prev) => [
          ...prev,
          ...curated.map((r) => r.id).filter((id) => !prev.includes(id)),
        ])
      }
    } finally {
      setAutoCurating(false)
    }
  }

  const handleLaunchPinChrome = async () => {
    if (!onLaunchPinterestCdp) return
    setLaunchingPinCdp(true)
    try {
      await onLaunchPinterestCdp(false)
    } finally {
      setLaunchingPinCdp(false)
    }
  }

  const toggleRefSelection = (id: number) => {
    setSelectedRefIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    )
  }

  const splitLines = (txt: string) =>
    txt
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean)

  const buildPayload = (autoStart: boolean): CreateJobPayload => {
    const variation_axes: JobVariationAxesPool = {
      camera_angles: splitLines(axesText.camera_angles),
      lighting: splitLines(axesText.lighting),
      compositions: splitLines(axesText.compositions),
      atmospheres: splitLines(axesText.atmospheres),
      color_palettes: splitLines(axesText.color_palettes || ""),
      surface_mediums: splitLines(axesText.surface_mediums || ""),
      custom_axis: splitLines(axesText.custom_axis),
      custom_axis_label: customAxisLabel.trim() || "Custom Variation Axis",
      custom_axis_2: splitLines(axesText.custom_axis_2 || ""),
      custom_axis_2_label: customAxis2Label.trim() || "Custom Variation Axis 2",
      enabled_axes: enabledAxes,
    }

    const normalizedMultiWeights =
      multiRatioEnabled
        ? normalizeRatioWeightsTo100(aspectRatioWeights, supportedRatios)
        : {}
    const useMultiWeights = Object.keys(normalizedMultiWeights).length > 1
    const primaryRatioForPayload = useMultiWeights
      ? Object.entries(normalizedMultiWeights).sort((a, b) => b[1] - a[1])[0][0]
      : aspectRatio

    return {
      theme: theme.trim(),
      primary_tag: primaryTag.trim() || theme.trim(),
      subject_tags: subjectTags,
      tag_domain: tagDomain || "auto",
      auto_map_tags: autoMapTags,
      category: category.trim(),
      filename_style: filenameStyle,
      preferred_cdp_slot: preferredCdpSlot,
      base_prompt: basePrompt.trim(),
      reference_mode: referenceMode,
      reference_strength: referenceStrength,
      carrier_override: carrierOverride,
      reverse_prompt_config:
        referenceMode === "ref_to_prompt" ? reverseConfig : undefined,
      realism_mode: realismMode,
      subject_focus: subjectFocus,
      subject_focus_weights: subjectFocusWeights,
      run_mode: runMode,
      target_count: Math.max(1, Math.round(Number(targetCount) || 6)),
      batch_size: Math.max(1, Math.round(Number(batchSize) || 4)),
      session_cap: Math.max(2, Math.round(Number(sessionCap) || 20)),
      cycle_references: cycleReferences,
      aspect_ratio: primaryRatioForPayload,
      aspect_ratio_weights: useMultiWeights ? normalizedMultiWeights : {},
      metadata_language: metadataLanguage,
      metadata_export_mode: metadataExportMode,
      include_prompt_csv: includePromptCsv,
      export_image_format: exportImageFormat,
      caption_prompt: captionPrompt.trim(),
      use_ai_caption_prompt: useAiCaptionPrompt,
      optimize_prompt_english: optimizePromptEnglish,
      model: selectedModel,
      export_root_dir: exportRootDir.trim() || undefined,
      preset_id: selectedPresetId,
      fixed_elements: {
        ...fixedElements,
        enabled_fixed: enabledFixed,
      },
      variation_axes,
      reference_ids: referenceMode === "prompt_only" ? [] : selectedRefIds,
      auto_start: autoStart,
    }
  }

  const handleSubmit = async (autoStart: boolean, forceClone = false) => {
    if (!theme.trim()) return
    setSubmitting(true)
    try {
      if (editingJob && !forceClone && onSaveEditedJob) {
        await onSaveEditedJob(editingJob.id, buildPayload(autoStart), autoStart)
      } else {
        await onCreateJob(buildPayload(autoStart))
      }
      setPreflightOpen(false)
    } finally {
      setSubmitting(false)
    }
  }

  const handleSaveSingleProfileOverride = async (
    modeId: ReferenceStrengthMode,
    override: Partial<ReferenceModeProfile>
  ) => {
    if (!onSaveReferenceProfiles) return
    const existingOverrides = { ...(settings?.reference_mode_profiles || {}) }
    existingOverrides[modeId] = override
    await onSaveReferenceProfiles(existingOverrides)
    if (
      modeId === referenceStrength &&
      referenceMode !== "prompt_only" &&
      !usePresetInRef
    ) {
      if (override.compositions) {
        setAxesText((prev) => ({
          ...prev,
          compositions: override.compositions!.join("\n"),
          lighting: (override.lighting || splitLines(prev.lighting)).join("\n"),
          custom_axis: (override.custom_axis || splitLines(prev.custom_axis)).join("\n"),
        }))
      }
      if (override.custom_axis_label) {
        setCustomAxisLabel(override.custom_axis_label)
      }
    }
  }

  const handleResetSingleProfileToFactory = async (
    modeId: ReferenceStrengthMode
  ) => {
    if (!onSaveReferenceProfiles) return
    const existingOverrides = { ...(settings?.reference_mode_profiles || {}) }
    delete existingOverrides[modeId]
    await onSaveReferenceProfiles(existingOverrides)
    const fac = factoryReferenceProfiles?.[modeId]
    if (
      fac &&
      modeId === referenceStrength &&
      referenceMode !== "prompt_only" &&
      !usePresetInRef
    ) {
      setAxesText((prev) => ({
        ...prev,
        compositions: fac.compositions.join("\n"),
        lighting: fac.lighting.join("\n"),
        custom_axis: fac.custom_axis.join("\n"),
      }))
      setCustomAxisLabel(fac.custom_axis_label)
    }
  }

  const handleResetAllProfilesToFactory = async () => {
    if (!onSaveReferenceProfiles) return
    await onSaveReferenceProfiles({})
    const fac = factoryReferenceProfiles?.[referenceStrength]
    if (fac && referenceMode !== "prompt_only" && !usePresetInRef) {
      setAxesText((prev) => ({
        ...prev,
        compositions: fac.compositions.join("\n"),
        lighting: fac.lighting.join("\n"),
        custom_axis: fac.custom_axis.join("\n"),
      }))
      setCustomAxisLabel(fac.custom_axis_label)
    }
  }

  const filteredRefs = React.useMemo(() => {
    if (referenceMode === "local_upload") {
      return references.filter((r) => r.source_type === "local_upload")
    }
    if (referenceMode === "pinterest") {
      return references.filter((r) => r.source_type === "pinterest")
    }
    if (referenceMode === "ref_to_prompt") {
      if (refPickerTab === "local_upload") {
        return references.filter((r) => r.source_type === "local_upload")
      }
      if (refPickerTab === "pinterest") {
        return references.filter((r) => r.source_type === "pinterest")
      }
      return references
    }
    return []
  }, [references, referenceMode, refPickerTab])

  const referenceUnsupported =
    referenceMode !== "prompt_only" &&
    referenceMode !== "ref_to_prompt" &&
    selectedRefIds.length > 0 &&
    currentModelInfo &&
    !currentModelInfo.supports_reference_image

  const parsedAngles = splitLines(axesText.camera_angles)
  const parsedLighting = splitLines(axesText.lighting)
  const parsedComps = splitLines(axesText.compositions)
  const parsedAtmos = splitLines(axesText.atmospheres)
  const parsedPalettes = splitLines(axesText.color_palettes || "")
  const parsedMediums = splitLines(axesText.surface_mediums || "")
  const parsedCustom = splitLines(axesText.custom_axis)
  const parsedCustom2 = splitLines(axesText.custom_axis_2 || "")

  const isRefPresetOff =
    referenceMode !== "prompt_only" &&
    referenceMode !== "ref_to_prompt" &&
    (!usePresetInRef || selectedPresetId === REFERENCE_ADAPTIVE_PRESET_ID)

  const activePresetLabel = isRefPresetOff
    ? "Off (Adaptive per reference)"
    : selectedPresetId === "ai_custom"
      ? "AI custom"
      : presets.find((p) => p.id === selectedPresetId)?.label || "Preset"

  const kwSlug = slugifyKeywordPreview(primaryTag || theme)
  const cleanTitleKw = formatPicassyKeyword(primaryTag || theme) || "Beautiful Image"
  const extPreview = exportImageFormat === "original" ? "orig" : exportImageFormat
  const sampleFile1 = filenameStyle === "studio_seq" ? `001_${kwSlug}` : `${kwSlug}-1`
  const sampleFile2 = filenameStyle === "studio_seq" ? `002_${kwSlug}` : `${kwSlug}-2`

  return (
    <div className="flex flex-col gap-5">
      {/* Editing Existing Set Banner (Step-Back Mode) */}
      {editingJob && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#525252] bg-[#1C1C1C] px-4 py-3">
          <div className="min-w-0">
            <p className="text-xs font-semibold text-[#FAFAFA]">
              Editing existing set #{editingJob.id}: &ldquo;{editingJob.theme}&rdquo;
            </p>
            <p className="mt-0.5 text-[11px] text-[#A3A3A3]">
              Adjust any setting below and click{" "}
              <strong className="text-[#F5F5F5]">Save changes &amp; review plan</strong>{" "}
              to update remaining shots in-place ({editingJob.counts.completed} already saved on disk are preserved).
            </p>
          </div>
          {onCancelEditingJob && (
            <StudioButton variant="secondary" onClick={onCancelEditingJob}>
              Start blank new set
            </StudioButton>
          )}
        </div>
      )}

      {/* Screen Header */}
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-[#2E2E2E] pb-4">
        <div>
          <h1 className="text-xl sm:text-2xl font-semibold tracking-tight text-[#F5F5F5]">
            {editingJob ? `Edit set #${editingJob.id} setup` : "Create image set"}
          </h1>
          <p className="mt-0.5 max-w-2xl text-xs sm:text-sm text-[#A3A3A3]">
            Set your Picassy keyword and visual source on the left, then configure size, Chrome slot, and export options on the right.
          </p>
        </div>

        <StudioBadge
          tone={currentModelInfo?.ready ? "emerald" : "neutral"}
          label={currentModelInfo?.status_label || "Provider standby"}
        />
      </div>

      {/* 2-Column Neutral Workbench */}
      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-12">
        {/* LEFT COLUMN (7/12) */}
        <div className="lg:col-span-7 flex flex-col gap-5">
          <StudioPanel noPadding>
            <div className="divide-y divide-[#2E2E2E]">
              {/* Section 1: Theme & Taxonomy */}
              <div className="p-4 sm:p-5 flex flex-col gap-4">
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-2">
                    <label
                      htmlFor="studio-theme-input"
                      className="text-xs font-semibold text-[#F5F5F5]"
                    >
                      Theme or subject *
                    </label>
                    <span className="font-mono-tech text-[11px] text-[#737373]">
                      {filenameStyle === "picassy_slug"
                        ? `${kwSlug}-1.${extPreview}`
                        : `001_${kwSlug}.${extPreview}`}
                    </span>
                  </div>
                  <input
                    id="studio-theme-input"
                    type="text"
                    value={theme}
                    onChange={(e) => {
                      const nextVal = e.target.value
                      setTheme(nextVal)
                      if (!primaryTagManualRef.current) {
                        setPrimaryTag(formatPicassyKeyword(nextVal))
                      }
                    }}
                    placeholder="Enter theme or keyword"
                    className="h-10 w-full rounded-md border border-[#383838] bg-[#262626] px-3.5 text-sm font-medium text-[#F5F5F5] placeholder:text-[#737373] outline-none transition-colors duration-150 focus:border-[#A3A3A3]"
                  />
                </div>

                {/* Primary Keyword + Category + Filename Rule */}
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
                  <div className="sm:col-span-5 relative flex flex-col gap-1">
                    <label
                      htmlFor="studio-primary-tag"
                      className="text-xs font-medium text-[#A3A3A3]"
                    >
                      Tag chính (Primary keyword) *
                    </label>
                    <input
                      id="studio-primary-tag"
                      type="text"
                      value={primaryTag}
                      onFocus={() => {
                        setPrimaryTagSuggestOpen(true)
                        const effDom = tagDomain !== "auto" && tagDomain !== "soft_universal" ? tagDomain : "all"
                        searchTaxonomyTags(primaryTag.trim(), effDom, "hard", 12)
                          .then(setPrimaryTagHits)
                          .catch(() => {})
                      }}
                      onBlur={() => {
                        window.setTimeout(() => setPrimaryTagSuggestOpen(false), 160)
                      }}
                      onChange={(e) => {
                        const v = e.target.value
                        primaryTagManualRef.current = v.trim().length > 0
                        setPrimaryTag(v)
                        setPrimaryTagSuggestOpen(true)
                        const effDom = tagDomain !== "auto" && tagDomain !== "soft_universal" ? tagDomain : "all"
                        searchTaxonomyTags(v.trim(), effDom, "all", 12)
                          .then(setPrimaryTagHits)
                          .catch(() => {})
                      }}
                      placeholder="Title Case keyword (gợi ý từ CSV)"
                      className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 text-xs sm:text-sm text-[#F5F5F5] placeholder:text-[#737373] outline-none focus:border-[#A3A3A3]"
                    />
                    {primaryTagSuggestOpen && primaryTagHits.length > 0 && (
                      <div className="absolute top-full left-0 right-0 z-30 mt-1 max-h-48 overflow-y-auto rounded-md border border-[#383838] bg-[#1C1C1C] py-1 shadow-xl">
                        {primaryTagHits.map((hit) => (
                          <button
                            key={`pt-${hit.domain}-${hit.tag}`}
                            type="button"
                            onMouseDown={(e) => {
                              e.preventDefault()
                              primaryTagManualRef.current = true
                              setPrimaryTag(hit.tag)
                              setPrimaryTagSuggestOpen(false)
                            }}
                            className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs text-[#F5F5F5] hover:bg-[#2A2A2A] cursor-pointer"
                          >
                            <span className="truncate">{hit.tag}</span>
                            <span className="shrink-0 font-mono-tech text-[10px] text-[#8A8A8A]">
                              {hit.domain}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="sm:col-span-4 flex flex-col gap-1">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Category (1 per set)
                    </label>
                    <Select
                      value={
                        categoryOptions.includes(category) ? category : categoryOptions[0]
                      }
                      onValueChange={(v) => {
                        if (!v) return
                        setCategory(v)
                        // Always apply the selected Category's Prompt CSV rule on category switch;
                        // operator can toggle the standalone Prompt CSV control anytime afterward!
                        setIncludePromptCsv(
                          resolveDefaultIncludePromptCsv(
                            v,
                            settings?.default_include_prompt_policy,
                            settings?.prompt_csv_categories
                          )
                        )
                        if (!realismManualRef.current) {
                          setRealismMode(getRecommendedRealismModeForCategory(v))
                        }
                        if (!refModeManualRef.current) {
                          const rec = getRecommendedRefModeForCategory(v)
                          setReferenceStrength(rec)
                          if (referenceMode !== "prompt_only" && !usePresetInRef) {
                            applyReferenceAdaptiveDefaults(rec)
                          }
                        }
                      }}
                    >
                      <SelectTrigger className="h-9 text-xs sm:text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {categoryOptions.map((cat) => (
                          <SelectItem key={cat} value={cat}>
                            {cat}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="sm:col-span-3 flex flex-col gap-1">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Filename rule
                    </label>
                    <Select
                      value={filenameStyle}
                      onValueChange={(v) => v && setFilenameStyle(v as FilenameStyle)}
                    >
                      <SelectTrigger className="h-9 text-xs sm:text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="picassy_slug">slug-1, 2…</SelectItem>
                        <SelectItem value="studio_seq">001_slug</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                {/* Fixed Subject Tags + Domain Lock (Sheet27 CSV) */}
                <div className="flex flex-col gap-3 rounded-md border border-[#262626] bg-[#171717] p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      <Switch
                        checked={autoMapTags}
                        onCheckedChange={(v) => {
                          restoredAutoMapRef.current = true
                          setAutoMapTags(v)
                        }}
                      />
                      <span className="text-xs font-medium text-[#F5F5F5]">
                        Tự động map tags (CSV)
                      </span>
                    </div>
                    <span className="text-[11px] text-[#8A8A8A]">
                      {autoMapTags
                        ? "Auto-map từ tag_taxonomy.csv"
                        : "Tắt auto-map — chỉ 1 tag chính"}
                    </span>
                  </div>

                  {autoMapTags ? (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
                      <div className="sm:col-span-8 flex flex-col gap-1">
                        <label className="text-xs font-medium text-[#A3A3A3]">
                          Tag chủ thể cố định từ đầu (tùy chọn — gõ để chọn từ Sheet27.csv)
                        </label>
                        <SubjectTagsPicker
                          value={subjectTags}
                          onChange={setSubjectTags}
                          domain={tagDomain}
                        />
                      </div>
                      <div className="sm:col-span-4 flex flex-col gap-1">
                        <label className="text-xs font-medium text-[#A3A3A3]">
                          Khóa chủ thể (Domain Gate)
                        </label>
                        <select
                          value={tagDomain}
                          onChange={(e) => setTagDomain(e.target.value)}
                          className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                        >
                          {TAG_DOMAIN_OPTIONS.map((opt) => (
                            <option key={opt.id} value={opt.id}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                  ) : (
                    <div className="rounded border border-[#2E2E2E] bg-[#1C1C1C] px-3 py-2 text-xs text-[#A3A3A3]">
                      Chỉ map đúng 1 Primary Tag:{" "}
                      <strong className="font-medium text-[#F5F5F5]">
                        {formatPicassyKeyword(primaryTag.trim() || theme.trim()) ||
                          "(chưa nhập)"}
                      </strong>
                    </div>
                  )}
                </div>

                {/* Shared Visual Direction */}
                <div className="flex flex-col gap-1">
                  <label
                    htmlFor="studio-base-prompt"
                    className="text-xs font-medium text-[#A3A3A3]"
                  >
                    Shared visual direction (optional)
                  </label>
                  <textarea
                    id="studio-base-prompt"
                    rows={2}
                    value={basePrompt}
                    onChange={(e) => setBasePrompt(e.target.value)}
                    placeholder="Focal objects, textures, or medium details shared across every shot…"
                    className="w-full rounded-md border border-[#2E2E2E] bg-[#262626] p-3 text-xs sm:text-sm text-[#F5F5F5] placeholder:text-[#737373] outline-none focus:border-[#A3A3A3]"
                  />
                </div>

                {/* Structure 1 + 2: Anti-AI Realism & Craft Physics Engine (Applies to BOTH Pure Prompt & Reference) */}
                <div className="flex flex-col gap-2 rounded-md border border-[#2E2E2E] bg-[#171717] p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      Độ chân thực &amp; Vật lý nghề (Anti-AI &amp; Craft physics)
                    </span>
                    <span className="font-mono-tech text-[10px] text-[#8A8A8A]">
                      {
                        REALISM_MODE_OPTIONS.find((rm) => rm.id === realismMode)
                          ?.badge
                      }
                    </span>
                  </div>

                  <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                    {REALISM_MODE_OPTIONS.map((rm) => {
                      const activeRm = realismMode === rm.id
                      return (
                        <button
                          key={rm.id}
                          type="button"
                          onClick={() => {
                            realismManualRef.current = true
                            setRealismMode(rm.id)
                          }}
                          className={cn(
                            "flex flex-col items-start gap-0.5 rounded border p-2 text-left transition-colors duration-150 cursor-pointer",
                            activeRm
                              ? "border-[#FAFAFA] bg-[#262626] text-[#F5F5F5]"
                              : "border-[#2E2E2E] bg-[#121212] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                          )}
                        >
                          <span
                            className={cn(
                              "text-xs font-semibold",
                              activeRm ? "text-[#FAFAFA]" : "text-[#D4D4D4]"
                            )}
                          >
                            {rm.label}
                          </span>
                          <span className="line-clamp-2 text-[10px] leading-snug text-[#8A8A8A]">
                            {rm.description}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>

                {/* Subject Focus & Weighted Mix (%) */}
                {(() => {
                  const zoneInfo = detectEnglishSubjectZoneLabel(theme, category)
                  const previewTotal =
                    runMode === "continuous" ? batchSize : targetCount
                  const quotas = computeFocusQuotasPreview(
                    previewTotal,
                    subjectFocusWeights
                  )
                  return (
                    <div className="flex flex-col gap-2.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[#F5F5F5]">
                          Tập trung chủ thể &amp; Mix tỷ lệ % (Subject focus)
                        </span>
                        {theme.trim() && subjectFocus !== "balanced" && (
                          <span className="rounded border border-[#383838] bg-[#262626] px-2 py-0.5 font-mono-tech text-[10px] text-[#D4D4D4]">
                            {zoneInfo.summary}
                          </span>
                        )}
                      </div>

                      <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                        {SUBJECT_FOCUS_OPTIONS.map((sf) => {
                          const activeSf = subjectFocus === sf.id
                          return (
                            <button
                              key={sf.id}
                              type="button"
                              onClick={() => setSubjectFocus(sf.id)}
                              className={cn(
                                "flex flex-col items-start gap-0.5 rounded border p-2 text-left transition-colors duration-150 cursor-pointer",
                                activeSf
                                  ? "border-[#FAFAFA] bg-[#262626] text-[#F5F5F5]"
                                  : "border-[#2E2E2E] bg-[#121212] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                              )}
                            >
                              <div className="flex w-full items-center justify-between gap-1">
                                <span
                                  className={cn(
                                    "truncate text-xs font-semibold",
                                    activeSf ? "text-[#FAFAFA]" : "text-[#D4D4D4]"
                                  )}
                                >
                                  {sf.label}
                                </span>
                              </div>
                              <span className="line-clamp-2 text-[10px] leading-snug text-[#8A8A8A]">
                                {sf.description}
                              </span>
                            </button>
                          )
                        })}
                      </div>

                      {subjectFocus === "weighted_mix" && (
                        <div className="mt-1 flex flex-col gap-2.5 rounded border border-[#2E2E2E] bg-[#121212] p-3">
                          {/* Quick Ratio Presets */}
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-[11px] font-medium text-[#A3A3A3]">
                              Chọn nhanh tỷ lệ (Hero / Balanced / Detail):
                            </span>
                            <div className="flex flex-wrap items-center gap-1.5">
                              {SUBJECT_FOCUS_MIX_PRESETS.map((preset) => {
                                const isMatch =
                                  subjectFocusWeights.hero_spotlight ===
                                    preset.weights.hero_spotlight &&
                                  subjectFocusWeights.balanced ===
                                    preset.weights.balanced &&
                                  subjectFocusWeights.detail_flatlay ===
                                    preset.weights.detail_flatlay
                                return (
                                  <button
                                    key={preset.label}
                                    type="button"
                                    title={preset.note}
                                    onClick={() =>
                                      setSubjectFocusWeights({ ...preset.weights })
                                    }
                                    className={cn(
                                      "rounded border px-2 py-0.5 font-mono-tech text-[10px] transition-colors cursor-pointer",
                                      isMatch
                                        ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                                        : "border-[#2E2E2E] bg-[#1C1C1C] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                                    )}
                                  >
                                    {preset.label}
                                  </button>
                                )
                              })}
                            </div>
                          </div>

                          {/* Proportional Visual Bar */}
                          <div className="flex h-2 w-full overflow-hidden rounded-full bg-[#262626]">
                            {subjectFocusWeights.hero_spotlight > 0 && (
                              <div
                                style={{
                                  width: `${subjectFocusWeights.hero_spotlight}%`,
                                }}
                                className="bg-[#FAFAFA] transition-all duration-150"
                                title={`Hero Spotlight: ${subjectFocusWeights.hero_spotlight}%`}
                              />
                            )}
                            {subjectFocusWeights.balanced > 0 && (
                              <div
                                style={{ width: `${subjectFocusWeights.balanced}%` }}
                                className="bg-[#737373] transition-all duration-150"
                                title={`Balanced Scene: ${subjectFocusWeights.balanced}%`}
                              />
                            )}
                            {subjectFocusWeights.detail_flatlay > 0 && (
                              <div
                                style={{
                                  width: `${subjectFocusWeights.detail_flatlay}%`,
                                }}
                                className="bg-[#404040] transition-all duration-150"
                                title={`Detail & Flatlay: ${subjectFocusWeights.detail_flatlay}%`}
                              />
                            )}
                          </div>

                          {/* 3 Auto-Balancing % Sliders */}
                          <div className="flex flex-col gap-2">
                            {(
                              [
                                [
                                  "hero_spotlight",
                                  "Hero Spotlight (Cận trung chủ thể 75%)",
                                  quotas.hero_spotlight,
                                ],
                                [
                                  "balanced",
                                  "Balanced Scene (Toàn cảnh phối đồ)",
                                  quotas.balanced,
                                ],
                                [
                                  "detail_flatlay",
                                  "Detail & Flatlay (Chất vải / Trải phẳng)",
                                  quotas.detail_flatlay,
                                ],
                              ] as const
                            ).map(([wKey, wLabel, shotCnt]) => (
                              <div
                                key={wKey}
                                className="grid grid-cols-12 items-center gap-2 text-xs"
                              >
                                <span className="col-span-5 truncate text-[11px] text-[#D4D4D4]">
                                  {wLabel}
                                </span>
                                <input
                                  type="range"
                                  min={0}
                                  max={100}
                                  step={5}
                                  value={subjectFocusWeights[wKey]}
                                  onChange={(e) =>
                                    setSubjectFocusWeights((prev) =>
                                      rebalanceFocusWeights(
                                        prev,
                                        wKey,
                                        Number(e.target.value)
                                      )
                                    )
                                  }
                                  className="col-span-4 accent-[#FAFAFA] cursor-pointer"
                                />
                                <div className="col-span-3 flex items-center justify-end gap-1.5 font-mono-tech">
                                  <input
                                    type="number"
                                    min={0}
                                    max={100}
                                    value={subjectFocusWeights[wKey]}
                                    onChange={(e) =>
                                      setSubjectFocusWeights((prev) =>
                                        rebalanceFocusWeights(
                                          prev,
                                          wKey,
                                          Number(e.target.value)
                                        )
                                      )
                                    }
                                    className="h-6 w-12 rounded border border-[#2E2E2E] bg-[#1C1C1C] px-1 text-right text-[11px] text-[#FAFAFA] outline-none focus:border-[#A3A3A3]"
                                  />
                                  <span className="text-[10px] text-[#8A8A8A]">
                                    % ({shotCnt})
                                  </span>
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  )
                })()}
              </div>

              {/* Section 2: Inspiration Source & References */}
              <div className="p-4 sm:p-5 flex flex-col gap-4">
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      Source mode
                    </span>
                    <span className="text-xs text-[#737373]">
                      {referenceMode === "prompt_only"
                        ? "Text prompt only"
                        : `${selectedRefIds.length} reference image(s) selected`}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    {[
                      {
                        id: "prompt_only" as ReferenceMode,
                        label: "Pure prompt",
                        sub: "Text brief & variation axes only",
                        icon: <Sparkle size={15} />,
                      },
                      {
                        id: "ref_to_prompt" as ReferenceMode,
                        label: "Ref → Prompt",
                        sub: "AI đọc ảnh mẫu → biến đổi prompt → vẽ thuần prompt",
                        icon: <MagicWand size={15} />,
                      },
                      {
                        id: "local_upload" as ReferenceMode,
                        label: "Reference upload",
                        sub: "Pair your own PNG, JPG, or WebP files",
                        icon: <UploadSimple size={15} />,
                      },
                      {
                        id: "pinterest" as ReferenceMode,
                        label: "Pinterest search",
                        sub: "Fetch candidates from keyword or URL",
                        icon: <Compass size={15} />,
                      },
                    ].map((mode) => {
                      const active = referenceMode === mode.id
                      return (
                        <button
                          key={mode.id}
                          type="button"
                          onClick={() => handleSwitchReferenceMode(mode.id)}
                          className={cn(
                            "flex items-start gap-2.5 rounded-md border p-3 text-left transition-colors duration-150 cursor-pointer",
                            active
                              ? "border-[#D4D4D4] bg-[#262626] text-[#F5F5F5]"
                              : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                          )}
                        >
                          <span
                            className={cn(
                              "mt-0.5 shrink-0",
                              active ? "text-[#F5F5F5]" : "text-[#737373]"
                            )}
                          >
                            {mode.icon}
                          </span>
                          <div className="min-w-0">
                            <p className="text-xs font-semibold text-[#F5F5F5]">
                              {mode.label}
                            </p>
                            <p className="mt-0.5 text-[11px] leading-snug text-[#A3A3A3]">
                              {mode.sub}
                            </p>
                          </div>
                        </button>
                      )
                    })}
                  </div>
                </div>

                {referenceMode !== "prompt_only" && (
                  <div className="flex flex-col gap-4 pt-1">
                    {referenceMode === "ref_to_prompt" ? (
                      <div className="flex flex-col gap-2.5">
                        <ReversePromptPanel
                          value={reverseConfig}
                          onChange={setReverseConfig}
                        />
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[11px] text-[#737373] mr-1">
                            Nguồn ảnh mẫu:
                          </span>
                          {(
                            [
                              ["all", "All refs"],
                              ["local_upload", "Uploaded"],
                              ["pinterest", "Pinterest"],
                            ] as const
                          ).map(([tabId, tabLabel]) => (
                            <button
                              key={tabId}
                              type="button"
                              onClick={() => setRefPickerTab(tabId)}
                              className={cn(
                                "rounded border px-2.5 py-1 text-[11px] font-medium cursor-pointer",
                                refPickerTab === tabId
                                  ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                                  : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:text-[#F5F5F5]"
                              )}
                            >
                              {tabLabel}
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : (
                    /* 6 Intent-Based Reference Modes + Edit & Reset */
                    <div className="flex flex-col gap-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <label className="text-xs font-medium text-[#F5F5F5]">
                          Chế độ bám ảnh mẫu theo chủ đề (Reference intent mode)
                        </label>
                        <div className="flex items-center gap-2">
                          {referenceProfiles &&
                            Object.values(referenceProfiles).some(
                              (p) => p.is_customized
                            ) && (
                              <button
                                type="button"
                                onClick={handleResetAllProfilesToFactory}
                                className="inline-flex items-center gap-1 rounded border border-[#383838] bg-[#1C1C1C] px-2 py-0.5 text-[11px] text-[#D4D4D4] hover:border-[#525252] hover:text-[#FAFAFA] cursor-pointer"
                                title="Khôi phục toàn bộ 6 chế độ về cài đặt gốc"
                              >
                                <ArrowCounterClockwise size={11} />
                                Reset tất cả về gốc
                              </button>
                            )}
                          <span className="font-mono-tech text-[11px] text-[#737373]">
                            Click Edit on any mode to customize
                          </span>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
                        {REFERENCE_STRENGTH_OPTIONS.map((opt) => {
                          const active = referenceStrength === opt.id
                          const prof = referenceProfiles?.[opt.id]
                          const displayLabel = prof?.label || opt.label
                          const displayDesc = prof?.description || opt.description
                          const isCustomized = Boolean(prof?.is_customized)
                          return (
                            <div
                              key={opt.id}
                              onClick={() => handleSelectReferenceStrength(opt.id)}
                              role="button"
                              tabIndex={0}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === " ") {
                                  e.preventDefault()
                                  handleSelectReferenceStrength(opt.id)
                                }
                              }}
                              className={cn(
                                "flex flex-col justify-between gap-1.5 rounded-md border p-2.5 text-left transition-colors duration-150 cursor-pointer",
                                active
                                  ? "border-[#FAFAFA] bg-[#262626] text-[#F5F5F5]"
                                  : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:border-[#404040]"
                              )}
                            >
                              <div className="flex w-full items-start justify-between gap-1.5">
                                <div className="min-w-0">
                                  <span className="block truncate text-xs font-semibold text-[#F5F5F5]">
                                    {displayLabel}
                                  </span>
                                  <span
                                    className={cn(
                                      "mt-0.5 inline-block rounded px-1.5 py-0.5 font-mono-tech text-[9px]",
                                      active
                                        ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                                        : "bg-[#262626] text-[#8A8A8A]"
                                    )}
                                  >
                                    {isCustomized ? "CUSTOMIZED" : opt.badge}
                                  </span>
                                </div>

                                <div className="flex items-center gap-1 shrink-0">
                                  {isCustomized && (
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation()
                                        void handleResetSingleProfileToFactory(opt.id)
                                      }}
                                      title="Quay lại cài đặt gốc cho chế độ này"
                                      className="flex size-6 items-center justify-center rounded border border-[#383838] bg-[#1C1C1C] text-[#A3A3A3] hover:text-[#FAFAFA] cursor-pointer"
                                    >
                                      <ArrowCounterClockwise size={11} />
                                    </button>
                                  )}
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      setEditingProfileModeId(opt.id)
                                    }}
                                    title={`Tùy biến câu lệnh & trục của "${displayLabel}"`}
                                    className="inline-flex h-6 items-center gap-1 rounded border border-[#383838] bg-[#1C1C1C] px-1.5 text-[10px] font-medium text-[#D4D4D4] hover:border-[#525252] hover:text-[#FAFAFA] cursor-pointer"
                                  >
                                    <PencilSimple size={10} />
                                    Edit
                                  </button>
                                </div>
                              </div>
                              <p className="text-[11px] leading-snug text-[#A3A3A3]">
                                {displayDesc}
                              </p>
                            </div>
                          )
                        })}
                      </div>

                      {/* Carrier Override Strip */}
                      <div className="mt-1 flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-[11px] font-semibold text-[#F5F5F5]">
                            Bề mặt thể hiện (Surface carrier override)
                          </span>
                          <span className="text-[11px] text-[#737373]">
                            {
                              CARRIER_OVERRIDE_OPTIONS.find(
                                (c) => c.id === carrierOverride
                              )?.description
                            }
                          </span>
                        </div>
                        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                          {CARRIER_OVERRIDE_OPTIONS.map((co) => {
                            const activeCo = carrierOverride === co.id
                            return (
                              <button
                                key={co.id}
                                type="button"
                                onClick={() => setCarrierOverride(co.id)}
                                className={cn(
                                  "rounded border px-2.5 py-1.5 text-left text-xs font-medium transition-colors cursor-pointer",
                                  activeCo
                                    ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                                    : "border-[#2E2E2E] bg-[#262626] text-[#D4D4D4] hover:border-[#404040]"
                                )}
                              >
                                {co.label}
                              </button>
                            )
                          })}
                        </div>
                      </div>
                    </div>
                    )}

                    {referenceMode === "local_upload" ||
                    (referenceMode === "ref_to_prompt" &&
                      refPickerTab !== "pinterest") ? (
                      <div
                        onDragOver={(e) => {
                          e.preventDefault()
                          setDragActive(true)
                        }}
                        onDragLeave={() => setDragActive(false)}
                        onDrop={handleDrop}
                        className={cn(
                          "flex flex-wrap items-center justify-between gap-3 rounded-md border border-dashed px-4 py-3.5 transition-colors duration-150",
                          dragActive
                            ? "border-[#FAFAFA] bg-[#262626]"
                            : "border-[#404040] bg-[#171717]"
                        )}
                      >
                        <input
                          ref={fileInputRef}
                          type="file"
                          accept="image/png,image/jpeg,image/webp"
                          multiple
                          onChange={handleFileChange}
                          className="hidden"
                        />
                        <div className="flex items-center gap-3">
                          <span className="flex size-9 items-center justify-center rounded-md border border-[#2E2E2E] bg-[#262626] text-[#F5F5F5]">
                            <UploadSimple size={18} />
                          </span>
                          <div>
                            <p className="text-xs font-medium text-[#F5F5F5]">
                              Drop reference images here or browse files
                            </p>
                            <p className="text-[11px] text-[#737373]">
                              PNG, JPG, WebP — optimized automatically before upload
                            </p>
                          </div>
                        </div>
                        <StudioButton
                          variant="secondary"
                          loading={uploading}
                          onClick={() => fileInputRef.current?.click()}
                          icon={<UploadSimple size={14} />}
                        >
                          {uploading ? "Uploading…" : "Choose files"}
                        </StudioButton>
                      </div>
                    ) : (
                      <div className="flex flex-col gap-2 rounded-md border border-[#2E2E2E] bg-[#171717] p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-medium text-[#F5F5F5]">
                              Discover Pinterest references
                            </span>
                            <StudioBadge
                              tone={pinterestCdp?.connected ? "emerald" : "neutral"}
                              label={
                                (settings?.pinterest_cdp_enabled ?? true) === false
                                  ? "CDP OFF (Rollback)"
                                  : pinterestCdp?.connected
                                    ? `Chrome :${pinterestCdp.port} Online`
                                    : `Chrome :${settings?.pinterest_cdp_port ?? 9226} Standby`
                              }
                            />
                            {(settings?.pinterest_cdp_enabled ?? true) &&
                              !pinterestCdp?.connected &&
                              onLaunchPinterestCdp && (
                                <button
                                  type="button"
                                  disabled={launchingPinCdp}
                                  onClick={handleLaunchPinChrome}
                                  className="rounded border border-[#383838] bg-[#262626] px-2 py-0.5 text-[10px] font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                                >
                                  {launchingPinCdp ? "Launching…" : "Launch :9226"}
                                </button>
                              )}
                          </div>
                          <span className="font-mono-tech text-[10px] text-[#737373]">
                            {settings?.pinterest_access_token_configured
                              ? "CDP + API v5 ready"
                              : "Isolated CDP · 0 API limit"}
                          </span>
                        </div>
                        <div className="flex flex-col sm:flex-row gap-2">
                          <input
                            type="text"
                            value={pinterestQuery}
                            onChange={(e) => setPinterestQuery(e.target.value)}
                            placeholder={
                              theme
                                ? `Keyword, Pin URL, or Board URL (defaults to "${theme}")`
                                : "Keyword, Pin URL (pinterest.com/pin/…), or Board URL"
                            }
                            className="h-9 flex-1 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 text-xs text-[#F5F5F5] placeholder:text-[#737373] outline-none focus:border-[#A3A3A3]"
                          />
                          <div className="flex items-center gap-1.5 rounded-md border border-[#2E2E2E] bg-[#262626] px-2 h-9 shrink-0">
                            <span className="text-[11px] text-[#A3A3A3] shrink-0">
                              Số ref
                            </span>
                            <input
                              type="number"
                              min={1}
                              value={pinterestLimitDraft}
                              onChange={(e) => {
                                const raw = e.target.value
                                setPinterestLimitDraft(raw)
                                const parsed = Math.round(Number(raw))
                                if (raw.trim() && Number.isFinite(parsed) && parsed >= 1) {
                                  setPinterestLimit(parsed)
                                }
                              }}
                              onBlur={() => {
                                const parsed = Math.round(Number(pinterestLimitDraft))
                                const safe = Number.isFinite(parsed) && parsed >= 1 ? parsed : Math.max(1, pinterestLimit)
                                setPinterestLimit(safe)
                                setPinterestLimitDraft(String(safe))
                              }}
                              aria-label="Số lượng ảnh ref"
                              className="h-7 w-16 bg-transparent text-center font-mono-tech text-xs text-[#F5F5F5] outline-none"
                            />
                          </div>
                          {onAutoCuratePinterest && (
                            <StudioButton
                              variant="primary"
                              loading={autoCurating}
                              disabled={discovering}
                              onClick={handlePinterestAutoCurate}
                              icon={<Sparkle size={14} />}
                              title="Tự động kiếm qua Chrome Pinterest :9226 -> Lọc size/ratio/dHash -> Muse CDP Contact-Sheet chọn ảnh sạch nhất"
                            >
                              {autoCurating ? "Curating…" : "Auto-Find & Curate"}
                            </StudioButton>
                          )}
                          <StudioButton
                            variant="secondary"
                            loading={discovering}
                            disabled={autoCurating}
                            onClick={handlePinterestDiscover}
                            icon={<Compass size={14} />}
                          >
                            {discovering ? "Fetching…" : "Fetch pins"}
                          </StudioButton>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[10px] text-[#737373] mr-0.5">
                            Chọn nhanh số ref:
                          </span>
                          {[10, 20, 30, 50].map((presetNum) => (
                            <button
                              key={presetNum}
                              type="button"
                              onClick={() => {
                                setPinterestLimit(presetNum)
                                setPinterestLimitDraft(String(presetNum))
                              }}
                              className={cn(
                                "rounded border px-2 py-0.5 font-mono-tech text-[10px] transition-colors cursor-pointer",
                                pinterestLimit === presetNum
                                  ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                                  : "border-[#2E2E2E] bg-[#1C1C1C] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                              )}
                            >
                              {presetNum}
                            </button>
                          ))}
                          <button
                            type="button"
                            onClick={() => {
                              const synced = Math.max(1, Math.round(Number(targetCount) || 6))
                              setPinterestLimit(synced)
                              setPinterestLimitDraft(String(synced))
                            }}
                            className={cn(
                              "rounded border px-2 py-0.5 font-mono-tech text-[10px] transition-colors cursor-pointer",
                              pinterestLimit === Math.max(1, Math.round(Number(targetCount) || 6))
                                ? "border-[#FAFAFA] bg-[#262626] text-[#FAFAFA] font-semibold"
                                : "border-[#2E2E2E] bg-[#1C1C1C] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                            )}
                            title="Đồng bộ số ảnh ref bằng đúng Target Count (1:1)"
                          >
                            = Số ảnh ({Math.max(1, Math.round(Number(targetCount) || 6))})
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Reference Grid */}
                    {filteredRefs.length > 0 && (
                      <div className="flex flex-col gap-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#A3A3A3]">
                          <span className="tabular-nums">
                            Selected <strong className="text-[#F5F5F5]">{selectedRefIds.length}</strong> of{" "}
                            <strong className="text-[#F5F5F5]">{filteredRefs.length}</strong> imported
                          </span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() =>
                                setSelectedRefIds(filteredRefs.map((r) => r.id))
                              }
                              className="rounded border border-[#383838] bg-[#262626] px-2.5 py-1 text-[11px] text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                            >
                              Select all
                            </button>
                            {selectedRefIds.length > 0 && (
                              <button
                                type="button"
                                onClick={() => setSelectedRefIds([])}
                                className="rounded border border-[#2E2E2E] bg-[#171717] px-2.5 py-1 text-[11px] text-[#A3A3A3] hover:text-[#F5F5F5] cursor-pointer"
                              >
                                Unselect
                              </button>
                            )}
                            {selectedRefIds.length > 0 && (
                              <button
                                type="button"
                                disabled={deletingRefBusy}
                                onClick={async () => {
                                  const idsToRemove = [...selectedRefIds]
                                  setDeletingRefBusy(true)
                                  try {
                                    setSelectedRefIds([])
                                    if (onBulkDeleteReferences) {
                                      await onBulkDeleteReferences({
                                        reference_ids: idsToRemove,
                                      })
                                    } else {
                                      for (const rid of idsToRemove) {
                                        await onDeleteReference(rid)
                                      }
                                    }
                                  } finally {
                                    setDeletingRefBusy(false)
                                  }
                                }}
                                className="inline-flex items-center gap-1 rounded border border-[#EF4444]/35 bg-[#262626] px-2.5 py-1 text-[11px] font-medium text-[#FCA5A5] hover:bg-[#EF4444]/15 cursor-pointer"
                              >
                                <Trash size={12} />
                                Delete selected ({selectedRefIds.length})
                              </button>
                            )}
                            <button
                              type="button"
                              disabled={deletingRefBusy}
                              onClick={async () => {
                                setDeletingRefBusy(true)
                                try {
                                  setSelectedRefIds([])
                                  if (onBulkDeleteReferences) {
                                    await onBulkDeleteReferences({
                                      source_type:
                                        referenceMode === "pinterest"
                                          ? "pinterest"
                                          : "local_upload",
                                    })
                                  } else {
                                    for (const r of filteredRefs) {
                                      await onDeleteReference(r.id)
                                    }
                                  }
                                } finally {
                                  setDeletingRefBusy(false)
                                }
                              }}
                              className="inline-flex items-center gap-1 rounded border border-[#2E2E2E] bg-[#171717] px-2.5 py-1 text-[11px] text-[#A3A3A3] hover:border-[#EF4444]/35 hover:text-[#FCA5A5] cursor-pointer"
                              title="Delete all imported reference images in this tab"
                            >
                              <Trash size={12} />
                              Delete all ({filteredRefs.length})
                            </button>
                          </div>
                        </div>

                        <div className="grid grid-cols-3 gap-2.5 sm:grid-cols-4 md:grid-cols-5">
                          {filteredRefs.map((ref) => {
                            const isSelected = selectedRefIds.includes(ref.id)
                            const orderIdx = selectedRefIds.indexOf(ref.id)
                            return (
                              <div
                                key={ref.id}
                                className={cn(
                                  "group relative overflow-hidden rounded-md border bg-[#121212] transition-colors duration-150",
                                  isSelected
                                    ? "border-[#FAFAFA] ring-1 ring-[#FAFAFA]"
                                    : "border-[#2E2E2E] opacity-85 hover:border-[#525252] hover:opacity-100"
                                )}
                              >
                                <button
                                  type="button"
                                  onClick={() => toggleRefSelection(ref.id)}
                                  className="block aspect-square w-full overflow-hidden bg-[#121212] cursor-pointer"
                                >
                                  <img
                                    src={getReferenceImageUrl(ref.id)}
                                    alt={ref.title}
                                    className="h-full w-full object-cover"
                                  />
                                </button>
                                <button
                                  type="button"
                                  disabled={deletingRefBusy}
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    setSelectedRefIds((prev) =>
                                      prev.filter((x) => x !== ref.id)
                                    )
                                    onDeleteReference(ref.id)
                                  }}
                                  aria-label={`Delete reference ${ref.id}`}
                                  title={`Delete reference #${ref.id}`}
                                  className="absolute top-1.5 right-1.5 z-10 flex size-6 shrink-0 items-center justify-center rounded border border-[#404040] bg-[#121212]/90 text-[#F5F5F5] transition-colors duration-150 hover:border-[#EF4444] hover:bg-[#EF4444] hover:text-white cursor-pointer"
                                >
                                  <Trash size={12} weight="bold" />
                                </button>
                                <div className="flex items-center justify-between border-t border-[#2E2E2E] bg-[#171717] px-2 py-1 font-mono-tech text-[10px] text-[#A3A3A3]">
                                  <span className="truncate">
                                    #{ref.id} · {ref.width}×{ref.height}
                                  </span>
                                </div>
                                {isSelected && (
                                  <span className="pointer-events-none absolute top-1.5 left-1.5 flex h-5 items-center gap-1 rounded bg-[#FAFAFA] px-1.5 font-mono-tech text-[10px] font-bold text-[#121212]">
                                    <CheckCircle size={11} weight="bold" />#{orderIdx + 1}
                                  </span>
                                )}
                              </div>
                            )
                          })}
                        </div>

                        <div className="flex items-center justify-between gap-3 rounded-md border border-[#2E2E2E] bg-[#171717] px-3.5 py-2.5">
                          <div>
                            <p className="text-xs font-medium text-[#F5F5F5]">
                              Cycle references across shots
                            </p>
                            <p className="text-[11px] text-[#737373]">
                              When target count ({targetCount}) exceeds selected references ({selectedRefIds.length}), rotate references with fresh axes.
                            </p>
                          </div>
                          <Switch
                            checked={cycleReferences}
                            onCheckedChange={setCycleReferences}
                          />
                        </div>
                      </div>
                    )}

                    {referenceUnsupported && (
                      <div className="rounded-md border border-[#EF4444]/35 bg-[#EF4444]/10 p-3 text-xs text-[#FCA5A5]">
                        Model <strong>{currentModelInfo?.label}</strong> does not accept reference images. Choose a reference-capable model or switch to Pure prompt.
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Section 3: Style Presets & Collapsible Variation Axes */}
              <div className="p-4 sm:p-5 flex flex-col gap-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                  <div className="flex items-center gap-2">
                    <Sliders size={15} className="text-[#A3A3A3]" />
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold text-[#F5F5F5]">
                        Style preset &amp; variation axes
                      </span>
                      <span className="rounded border border-[#2E2E2E] bg-[#262626] px-2 py-0.5 text-[11px] text-[#A3A3A3]">
                        {activePresetLabel}
                      </span>
                      {aiSuggestSource && (
                        <span className="rounded border border-[#404040] bg-[#262626] px-2 py-0.5 text-[11px] text-[#F5F5F5]">
                          {aiSuggestSource}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {referenceMode !== "prompt_only" && (
                      <label className="mr-1 inline-flex h-8 items-center gap-2 rounded-md border border-[#2E2E2E] bg-[#171717] px-2.5 text-xs text-[#F5F5F5] cursor-pointer">
                        <span>Use preset</span>
                        <Switch
                          checked={usePresetInRef}
                          onCheckedChange={handleTogglePresetInRef}
                        />
                      </label>
                    )}
                    <button
                      type="button"
                      onClick={() => setShowImportDialog(true)}
                      title="Copy master prompt and import JSON axes"
                      className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[#383838] bg-[#262626] px-2.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                    >
                      <FileCode size={13} className="text-[#A3A3A3]" />
                      JSON Import
                    </button>
                    <button
                      type="button"
                      disabled={suggestingAxes}
                      onClick={handleSuggestAxes}
                      className={cn(
                        "inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors duration-150 cursor-pointer",
                        selectedPresetId === "ai_custom"
                          ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                          : "border-[#383838] bg-[#262626] text-[#F5F5F5] hover:border-[#525252]"
                      )}
                    >
                      <MagicWand
                        size={13}
                        className={suggestingAxes ? "animate-spin" : ""}
                      />
                      {suggestingAxes ? "Analyzing…" : "AI suggest"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowAxesConfig((v) => !v)}
                      className="inline-flex h-8 items-center gap-1 rounded-md border border-[#2E2E2E] bg-[#171717] px-2.5 text-xs font-medium text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5] cursor-pointer"
                    >
                      <span>{showAxesConfig ? "Hide axes" : "Edit axes"}</span>
                      <CaretDown
                        size={12}
                        className={cn(
                          "transition-transform duration-150",
                          showAxesConfig && "rotate-180"
                        )}
                      />
                    </button>
                  </div>
                </div>

                {suggestError && (
                  <div className="rounded-md border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#FCA5A5]">
                    {suggestError}
                  </div>
                )}

                {isRefPresetOff && (
                  <p className="text-[11px] leading-relaxed text-[#A3A3A3]">
                    Preset đang <strong className="text-[#F5F5F5]">Tắt (mặc định cho ảnh mẫu)</strong>: tự động giữ nguyên kiểu trình bày của từng tấm ảnh gốc (giấy ra giấy, trên da ra trên da) và chỉ biến đổi thiết kế họa tiết bên trong. Bật công tắc <strong className="text-[#F5F5F5]">Use preset</strong> hoặc bấm vào một ô dưới đây nếu bạn cố ý muốn ép chung một phong cách camera/phông nền cho cả bộ.
                  </p>
                )}

                <div
                  className={cn(
                    "grid grid-cols-2 gap-2 sm:grid-cols-4 transition-opacity duration-150",
                    isRefPresetOff && "opacity-50 hover:opacity-90"
                  )}
                >
                  {presets.map((p) => {
                    const isSelected = !isRefPresetOff && selectedPresetId === p.id
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => handleApplyPreset(p.id)}
                        className={cn(
                          "flex flex-col items-start rounded-md border p-2.5 text-left transition-colors duration-150 cursor-pointer",
                          isSelected
                            ? "border-[#D4D4D4] bg-[#262626] text-[#F5F5F5]"
                            : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                        )}
                      >
                        <span className="text-xs font-semibold">{p.label}</span>
                        <span className="mt-0.5 line-clamp-1 text-[10px] text-[#737373]">
                          {p.description}
                        </span>
                      </button>
                    )
                  })}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#2E2E2E] bg-[#171717] px-3 py-2 text-xs">
                  <div className="min-w-0 flex-1 truncate text-[#A3A3A3]">
                    <span className="font-medium text-[#F5F5F5]">Style lock: </span>
                    {isRefPresetOff
                      ? "Adaptive per reference image (carrier-locked: paper stays paper, skin stays skin)"
                      : fixedElements.style || "Adaptive high-resolution visual style"}
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowShotPreview((v) => !v)}
                    className="shrink-0 text-[11px] font-medium text-[#F5F5F5] hover:underline cursor-pointer"
                  >
                    {showShotPreview ? "Hide preview" : "Preview 4 shots"}
                  </button>
                </div>

                {showShotPreview && (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {[0, 1, 2, 3].map((idx) => {
                      const angle =
                        parsedAngles[idx % Math.max(1, parsedAngles.length)] ||
                        "Hero angle"
                      const comp =
                        parsedComps[(idx * 2 + 1) % Math.max(1, parsedComps.length)] ||
                        "Rule of thirds"
                      const light =
                        parsedLighting[
                          (idx * 3 + 2) % Math.max(1, parsedLighting.length)
                        ] || "Natural light"
                      const atmos =
                        parsedAtmos[(idx * 5 + 3) % Math.max(1, parsedAtmos.length)] ||
                        "Authentic ground"
                      const paletteVal =
                        parsedPalettes[
                          (idx * 11) % Math.max(1, parsedPalettes.length)
                        ] || ""
                      const mediumVal =
                        parsedMediums[
                          (idx * 13 + 1) % Math.max(1, parsedMediums.length)
                        ] || ""
                      const customVal =
                        parsedCustom[(idx * 7) % Math.max(1, parsedCustom.length)] || ""
                      const custom2Val =
                        parsedCustom2[(idx * 17) % Math.max(1, parsedCustom2.length)] || ""
                      const pairedRefId =
                        referenceMode !== "prompt_only" && selectedRefIds.length > 0
                          ? cycleReferences || idx < selectedRefIds.length
                            ? selectedRefIds[idx % selectedRefIds.length]
                            : null
                          : null

                      const previewTotal =
                        runMode === "fixed"
                          ? Math.max(4, Number(targetCount) || 6)
                          : Math.max(4, Number(batchSize) || 4)
                      const ratioPreviewList = multiRatioEnabled
                        ? computeRatioPreviewSchedule(previewTotal, aspectRatio, aspectRatioWeights)
                        : []
                      const shotPreviewRatio =
                        (multiRatioEnabled && ratioPreviewList[idx]) || aspectRatio

                      return (
                        <div
                          key={idx}
                          className="rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5 space-y-1.5"
                        >
                          <div className="flex items-center justify-between font-mono-tech text-[11px]">
                            <span className="font-semibold text-[#F5F5F5]">
                              Shot #{String(idx + 1).padStart(2, "0")}
                            </span>
                            <span className="text-[#A3A3A3]">
                              {pairedRefId ? `Ref #${pairedRefId}` : "Prompt"} ·{" "}
                              {shotPreviewRatio}
                            </span>
                          </div>
                          <div className="grid grid-cols-2 gap-1 text-[11px] text-[#A3A3A3]">
                            {(enabledAxes.camera_angles ?? true) && (
                              <span className="truncate" title={angle}>
                                • {angle}
                              </span>
                            )}
                            {(enabledAxes.compositions ?? true) && (
                              <span className="truncate" title={comp}>
                                • {comp}
                              </span>
                            )}
                            {(enabledAxes.lighting ?? true) && (
                              <span className="truncate" title={light}>
                                • {light}
                              </span>
                            )}
                            {(enabledAxes.atmospheres ?? true) && (
                              <span className="truncate" title={atmos}>
                                • {atmos}
                              </span>
                            )}
                            {(enabledAxes.surface_mediums ?? false) && mediumVal && (
                              <span className="truncate text-[#D4D4D4]" title={mediumVal}>
                                • Medium: {mediumVal}
                              </span>
                            )}
                            {(enabledAxes.color_palettes ?? false) && paletteVal && (
                              <span className="truncate text-[#D4D4D4]" title={paletteVal}>
                                • Palette: {paletteVal}
                              </span>
                            )}
                            {(enabledAxes.custom_axis ?? false) && customVal && (
                              <span
                                className="col-span-2 truncate text-[#D4D4D4]"
                                title={customVal}
                              >
                                • {customAxisLabel}: {customVal}
                              </span>
                            )}
                            {(enabledAxes.custom_axis_2 ?? false) && custom2Val && (
                              <span
                                className="col-span-2 truncate text-[#D4D4D4]"
                                title={custom2Val}
                              >
                                • {customAxis2Label}: {custom2Val}
                              </span>
                            )}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}

                {showAxesConfig && (
                  <div className="flex flex-col gap-4 border-t border-[#2E2E2E] pt-4">
                    <div>
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#F5F5F5]">
                          <LockKey size={13} className="text-[#A3A3A3]" />
                          Locked continuity across set
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            setFixedElements({
                              subject: "",
                              style: "",
                              color_palette: "",
                              brand_mood: "",
                            })
                          }
                          className="text-xs text-[#A3A3A3] hover:text-[#F5F5F5] cursor-pointer"
                        >
                          Clear overrides
                        </button>
                      </div>
                      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                        {(
                          [
                            ["subject", "Subject / framing lock", "Front-facing or focal lock"],
                            ["style", "Visual style / medium", "Medium, lens, rendering style"],
                            ["color_palette", "Color palette", "Shared tones & contrast"],
                            ["brand_mood", "Mood & tone", "Editorial atmosphere"],
                          ] as const
                        ).map(([fKey, fLabel, fPlaceholder]) => {
                          const isOn = enabledFixed[fKey] ?? true
                          return (
                            <div
                              key={fKey}
                              className={cn(
                                "flex flex-col gap-1 transition-opacity",
                                !isOn && "opacity-45"
                              )}
                            >
                              <div className="flex items-center justify-between">
                                <span className="text-xs text-[#A3A3A3]">{fLabel}</span>
                                <Switch
                                  checked={isOn}
                                  onCheckedChange={(v) =>
                                    setEnabledFixed((ef) => ({ ...ef, [fKey]: v }))
                                  }
                                />
                              </div>
                              <input
                                type="text"
                                disabled={!isOn}
                                value={fixedElements[fKey] || ""}
                                onChange={(e) =>
                                  setFixedElements((f) => ({
                                    ...f,
                                    [fKey]: e.target.value,
                                  }))
                                }
                                placeholder={fPlaceholder}
                                className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 text-xs text-[#F5F5F5]"
                              />
                            </div>
                          )
                        })}
                      </div>
                    </div>

                    <div>
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#F5F5F5]">
                          <ArrowsClockwise size={13} className="text-[#A3A3A3]" />
                          Rotated variation axes (1 option per line)
                        </span>
                        <span className="text-[11px] text-[#737373]">
                          Disable Camera angles for flat-lay, wallpaper, or front-facing art
                        </span>
                      </div>

                      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                        <div
                          className={cn(
                            "flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.camera_angles ?? true) && "opacity-50"
                          )}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="inline-flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                              <Camera size={13} className="text-[#A3A3A3]" /> Camera angles{" "}
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedAngles.length})
                              </span>
                            </span>
                            <Switch
                              checked={enabledAxes.camera_angles ?? true}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, camera_angles: v }))
                              }
                            />
                          </div>
                          <textarea
                            rows={3}
                            disabled={!(enabledAxes.camera_angles ?? true)}
                            value={axesText.camera_angles}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                camera_angles: e.target.value,
                              }))
                            }
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.compositions ?? true) && "opacity-50"
                          )}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="inline-flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                              <GridFour size={13} className="text-[#A3A3A3]" /> Compositions{" "}
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedComps.length})
                              </span>
                            </span>
                            <Switch
                              checked={enabledAxes.compositions ?? true}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, compositions: v }))
                              }
                            />
                          </div>
                          <textarea
                            rows={3}
                            disabled={!(enabledAxes.compositions ?? true)}
                            value={axesText.compositions}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                compositions: e.target.value,
                              }))
                            }
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.lighting ?? true) && "opacity-50"
                          )}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="inline-flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                              <SunDim size={13} className="text-[#A3A3A3]" /> Lighting{" "}
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedLighting.length})
                              </span>
                            </span>
                            <Switch
                              checked={enabledAxes.lighting ?? true}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, lighting: v }))
                              }
                            />
                          </div>
                          <textarea
                            rows={3}
                            disabled={!(enabledAxes.lighting ?? true)}
                            value={axesText.lighting}
                            onChange={(e) =>
                              setAxesText((a) => ({ ...a, lighting: e.target.value }))
                            }
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.atmospheres ?? true) && "opacity-50"
                          )}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="inline-flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                              <Wind size={13} className="text-[#A3A3A3]" /> Grounds &amp; settings{" "}
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedAtmos.length})
                              </span>
                            </span>
                            <Switch
                              checked={enabledAxes.atmospheres ?? true}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, atmospheres: v }))
                              }
                            />
                          </div>
                          <textarea
                            rows={3}
                            disabled={!(enabledAxes.atmospheres ?? true)}
                            value={axesText.atmospheres}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                atmospheres: e.target.value,
                              }))
                            }
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "sm:col-span-2 flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.custom_axis ?? false) && "opacity-55"
                          )}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2 flex-1 min-w-[200px]">
                              <Sparkle size={13} className="text-[#A3A3A3] shrink-0" />
                              <input
                                type="text"
                                value={customAxisLabel}
                                onChange={(e) => setCustomAxisLabel(e.target.value)}
                                placeholder="Custom axis 1 name"
                                className="h-7 flex-1 rounded border border-[#2E2E2E] bg-[#262626] px-2 text-xs font-medium text-[#F5F5F5] outline-none"
                              />
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedCustom.length})
                              </span>
                            </div>
                            <Switch
                              checked={enabledAxes.custom_axis ?? false}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, custom_axis: v }))
                              }
                            />
                          </div>
                          <textarea
                            rows={2}
                            disabled={!(enabledAxes.custom_axis ?? false)}
                            value={axesText.custom_axis}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                custom_axis: e.target.value,
                              }))
                            }
                            placeholder="Custom axis 1 variations (1 per line)"
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "sm:col-span-2 flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.custom_axis_2 ?? false) && "opacity-55"
                          )}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2 flex-1 min-w-[200px]">
                              <Sparkle size={13} className="text-[#A3A3A3] shrink-0" />
                              <input
                                type="text"
                                value={customAxis2Label}
                                onChange={(e) => setCustomAxis2Label(e.target.value)}
                                placeholder="Custom axis 2 name"
                                className="h-7 flex-1 rounded border border-[#2E2E2E] bg-[#262626] px-2 text-xs font-medium text-[#F5F5F5] outline-none"
                              />
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedCustom2.length})
                              </span>
                            </div>
                            <Switch
                              checked={enabledAxes.custom_axis_2 ?? false}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, custom_axis_2: v }))
                              }
                            />
                          </div>
                          <textarea
                            rows={2}
                            disabled={!(enabledAxes.custom_axis_2 ?? false)}
                            value={axesText.custom_axis_2 || ""}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                custom_axis_2: e.target.value,
                              }))
                            }
                            placeholder="Custom axis 2 variations (1 per line)"
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.color_palettes ?? false) && "opacity-55"
                          )}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="inline-flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                              <Sliders size={13} className="text-[#A3A3A3]" /> Rotating colorways{" "}
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedPalettes.length})
                              </span>
                            </span>
                            <Switch
                              checked={enabledAxes.color_palettes ?? false}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, color_palettes: v }))
                              }
                            />
                          </div>
                          <p className="text-[10px] text-[#737373]">
                            Bật để xoay màu từng ảnh (tự thay thế Color palette cố định).
                          </p>
                          <textarea
                            rows={2}
                            disabled={!(enabledAxes.color_palettes ?? false)}
                            value={axesText.color_palettes || ""}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                color_palettes: e.target.value,
                              }))
                            }
                            placeholder="Rotating colorways (1 per line)"
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>

                        <div
                          className={cn(
                            "flex flex-col gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5",
                            !(enabledAxes.surface_mediums ?? false) && "opacity-55"
                          )}
                        >
                          <div className="flex items-center justify-between text-xs">
                            <span className="inline-flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                              <MagicWand size={13} className="text-[#A3A3A3]" /> Surface &amp; medium{" "}
                              <span className="font-mono-tech text-[10px] text-[#737373]">
                                ({parsedMediums.length})
                              </span>
                            </span>
                            <Switch
                              checked={enabledAxes.surface_mediums ?? false}
                              onCheckedChange={(v) =>
                                setEnabledAxes((ea) => ({ ...ea, surface_mediums: v }))
                              }
                            />
                          </div>
                          <p className="text-[10px] text-[#737373]">
                            Bật để xoay chất liệu/medium thật (tự nhường chỗ Visual style cố định).
                          </p>
                          <textarea
                            rows={2}
                            disabled={!(enabledAxes.surface_mediums ?? false)}
                            value={axesText.surface_mediums || ""}
                            onChange={(e) =>
                              setAxesText((a) => ({
                                ...a,
                                surface_mediums: e.target.value,
                              }))
                            }
                            placeholder="Surface & medium variations (1 per line)"
                            className="rounded border border-[#2E2E2E] bg-[#121212] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                          />
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center justify-between border-t border-[#2E2E2E] pt-3">
                      <span className="text-xs text-[#A3A3A3]">
                        Write visual prompts in English while generating metadata in{" "}
                        {metadataLanguage}
                      </span>
                      <Switch
                        checked={optimizePromptEnglish}
                        onCheckedChange={setOptimizePromptEnglish}
                      />
                    </div>
                  </div>
                )}
              </div>
            </div>
          </StudioPanel>
        </div>

        {/* RIGHT STICKY COLUMN (5/12) */}
        <div className="lg:col-span-5 lg:sticky lg:top-16 flex flex-col gap-5">
          <StudioPanel noPadding>
            <div className="divide-y divide-[#2E2E2E]">
              {/* Geometry & Set Size */}
              <div className="p-4 sm:p-5 flex flex-col gap-4">
                <div className="flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      Aspect ratio
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setMultiRatioEnabled((prev) => {
                          const next = !prev
                          if (next) {
                            const existingKeys = Object.keys(aspectRatioWeights).filter(
                              (k) => (aspectRatioWeights[k] || 0) > 0 && supportedRatios.includes(k)
                            )
                            if (existingKeys.length < 2) {
                              const primary = supportedRatios.includes(aspectRatio)
                                ? aspectRatio
                                : supportedRatios[0] || "1:1"
                              const secondary =
                                supportedRatios.find((x) => x === "2:3" && x !== primary) ||
                                supportedRatios.find((x) => x === "4:5" && x !== primary) ||
                                supportedRatios.find((x) => x !== primary)
                              if (secondary) {
                                setAspectRatioWeights({ [primary]: 60, [secondary]: 40 })
                                setRatioWeightDrafts({})
                              }
                            }
                          }
                          return next
                        })
                      }}
                      className={cn(
                        "rounded border px-2 py-0.5 text-[11px] font-medium transition-colors cursor-pointer",
                        multiRatioEnabled
                          ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                          : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:text-[#F5F5F5]"
                      )}
                    >
                      {multiRatioEnabled ? "Đang xoay nhiều tỷ lệ (%)" : "Xoay nhiều tỷ lệ (%)"}
                    </button>
                  </div>

                  <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5">
                    {supportedRatios.map((r) => {
                      const meta = RATIO_META[r] || {
                        label: r,
                        res: "",
                        wClass: "w-4",
                        hClass: "h-4",
                      }
                      const weightVal = Number(aspectRatioWeights[r] || 0)
                      const active = multiRatioEnabled ? weightVal > 0 : aspectRatio === r
                      return (
                        <button
                          key={r}
                          type="button"
                          onClick={() => {
                            if (!multiRatioEnabled) {
                              setAspectRatio(r)
                              return
                            }
                            const currentKeys = supportedRatios.filter(
                              (k) => (aspectRatioWeights[k] || 0) > 0
                            )
                            if (currentKeys.includes(r)) {
                              if (currentKeys.length <= 1) return
                              const remaining = currentKeys.filter((k) => k !== r)
                              setAspectRatioWeights(distributeEqualRatioWeights(remaining))
                            } else {
                              const nextKeys = [...currentKeys, r]
                              setAspectRatioWeights(distributeEqualRatioWeights(nextKeys))
                            }
                            setRatioWeightDrafts({})
                          }}
                          className={cn(
                            "flex flex-col items-center justify-center gap-1 rounded-md border py-2 px-1 transition-colors duration-150 cursor-pointer",
                            active
                              ? "border-[#FAFAFA] bg-[#262626] text-[#F5F5F5]"
                              : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                          )}
                        >
                          <div className="flex h-6 items-center justify-center">
                            <span
                              className={cn(
                                "rounded-[2px] border-[1.5px]",
                                meta.wClass,
                                meta.hClass,
                                active
                                  ? "border-[#FAFAFA] bg-[#FAFAFA]/15"
                                  : "border-[#737373] bg-transparent"
                              )}
                            />
                          </div>
                          <div className="text-center leading-tight">
                            <p className="font-mono-tech text-[11px] font-semibold">
                              {r}
                            </p>
                            <p className="text-[10px] text-[#737373]">
                              {multiRatioEnabled && active ? `${weightVal}%` : meta.label}
                            </p>
                          </div>
                        </button>
                      )
                    })}
                  </div>

                  {multiRatioEnabled && (() => {
                    const activeRatios = supportedRatios.filter(
                      (k) => (aspectRatioWeights[k] || 0) > 0
                    )
                    const totalPct = activeRatios.reduce(
                      (s, k) => s + (Number(aspectRatioWeights[k]) || 0),
                      0
                    )
                    const normPreview = normalizeRatioWeightsTo100(
                      aspectRatioWeights,
                      supportedRatios
                    )
                    const simCount =
                      runMode === "fixed"
                        ? Math.max(1, Number(targetCount) || 6)
                        : Math.max(1, Number(batchSize) || 4)
                    const simSchedule = computeRatioPreviewSchedule(
                      simCount,
                      aspectRatio,
                      normPreview
                    )
                    const countsByRatio: Record<string, number> = {}
                    for (const rr of simSchedule) {
                      countsByRatio[rr] = (countsByRatio[rr] || 0) + 1
                    }
                    return (
                      <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5 flex flex-col gap-2">
                        <div className="flex flex-wrap items-center justify-between gap-1.5">
                          <div className="flex flex-wrap items-center gap-1">
                            {supportedRatios.includes("2:3") && supportedRatios.includes("4:5") && (
                              <button
                                type="button"
                                onClick={() => {
                                  setAspectRatioWeights({ "2:3": 60, "4:5": 40 })
                                  setRatioWeightDrafts({})
                                }}
                                className="rounded border border-[#2E2E2E] bg-[#262626] px-2 py-0.5 text-[10px] text-[#D4D4D4] hover:border-[#525252] cursor-pointer"
                              >
                                60% 2:3 · 40% 4:5
                              </button>
                            )}
                            {supportedRatios.includes("4:5") &&
                              supportedRatios.includes("9:16") &&
                              supportedRatios.includes("1:1") && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setAspectRatioWeights({ "4:5": 50, "9:16": 30, "1:1": 20 })
                                    setRatioWeightDrafts({})
                                  }}
                                  className="rounded border border-[#2E2E2E] bg-[#262626] px-2 py-0.5 text-[10px] text-[#D4D4D4] hover:border-[#525252] cursor-pointer"
                                >
                                  50% 4:5 · 30% 9:16 · 20% 1:1
                                </button>
                              )}
                            <button
                              type="button"
                              onClick={() => {
                                setAspectRatioWeights(
                                  distributeEqualRatioWeights(
                                    activeRatios.length >= 2
                                      ? activeRatios
                                      : supportedRatios.slice(0, 3)
                                  )
                                )
                                setRatioWeightDrafts({})
                              }}
                              className="rounded border border-[#2E2E2E] bg-[#262626] px-2 py-0.5 text-[10px] text-[#D4D4D4] hover:border-[#525252] cursor-pointer"
                            >
                              Chia đều
                            </button>
                          </div>

                          <div className="flex items-center gap-1.5">
                            <span
                              className={cn(
                                "font-mono-tech text-[10px]",
                                totalPct === 100 ? "text-[#A3A3A3]" : "text-[#F59E0B]"
                              )}
                            >
                              Tổng: {totalPct}%
                            </span>
                            {totalPct !== 100 && activeRatios.length > 0 && (
                              <button
                                type="button"
                                onClick={() => {
                                  setAspectRatioWeights(normPreview)
                                  setRatioWeightDrafts({})
                                }}
                                className="rounded border border-[#525252] bg-[#262626] px-1.5 py-0.5 text-[10px] font-medium text-[#FAFAFA] hover:bg-[#333333] cursor-pointer"
                              >
                                Chuẩn hóa 100%
                              </button>
                            )}
                          </div>
                        </div>

                        <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
                          {activeRatios.map((r) => {
                            const draftVal =
                              ratioWeightDrafts[r] ?? String(aspectRatioWeights[r] ?? 0)
                            return (
                              <div
                                key={r}
                                className="flex items-center justify-between gap-1.5 rounded border border-[#2E2E2E] bg-[#121212] px-2 py-1"
                              >
                                <span className="font-mono-tech text-[11px] font-semibold text-[#F5F5F5]">
                                  {r}
                                </span>
                                <div className="flex items-center gap-1">
                                  <input
                                    type="number"
                                    min={1}
                                    max={100}
                                    value={draftVal}
                                    onChange={(e) => {
                                      const raw = e.target.value
                                      setRatioWeightDrafts((d) => ({ ...d, [r]: raw }))
                                      const n = Number(raw)
                                      if (raw.trim() !== "" && Number.isFinite(n)) {
                                        setAspectRatioWeights((prev) => ({
                                          ...prev,
                                          [r]: Math.max(0, Math.min(100, Math.round(n))),
                                        }))
                                      }
                                    }}
                                    onBlur={() => {
                                      const parsed = Number(ratioWeightDrafts[r])
                                      const clamped =
                                        Number.isFinite(parsed) && parsed > 0
                                          ? Math.min(100, Math.round(parsed))
                                          : 10
                                      setAspectRatioWeights((prev) => ({ ...prev, [r]: clamped }))
                                      setRatioWeightDrafts((d) => {
                                        const next = { ...d }
                                        delete next[r]
                                        return next
                                      })
                                    }}
                                    className="w-12 rounded border border-[#2E2E2E] bg-[#1C1C1C] px-1.5 py-0.5 text-right font-mono-tech text-[11px] text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                                  />
                                  <span className="text-[10px] text-[#737373]">%</span>
                                </div>
                              </div>
                            )
                          })}
                        </div>

                        <p className="font-mono-tech text-[10px] text-[#737373]">
                          Dự kiến ({simCount} ảnh):{" "}
                          {Object.entries(countsByRatio)
                            .map(([k, cnt]) => `${cnt}× ${k}`)
                            .join(" · ")}
                        </p>
                      </div>
                    )
                  })()}
                </div>

                {/* Batch Mode & Count */}
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
                  <div className="sm:col-span-5 flex flex-col gap-1">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Batch mode
                    </label>
                    <div className="grid grid-cols-2 rounded-md border border-[#2E2E2E] bg-[#171717] p-0.5 h-9">
                      <button
                        type="button"
                        onClick={() => setRunMode("fixed")}
                        className={cn(
                          "rounded text-xs font-medium transition-colors duration-150 cursor-pointer",
                          runMode === "fixed"
                            ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                            : "text-[#737373] hover:text-[#F5F5F5]"
                        )}
                      >
                        Fixed
                      </button>
                      <button
                        type="button"
                        onClick={() => setRunMode("continuous")}
                        className={cn(
                          "rounded text-xs font-medium transition-colors duration-150 cursor-pointer",
                          runMode === "continuous"
                            ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                            : "text-[#737373] hover:text-[#F5F5F5]"
                        )}
                      >
                        Waves
                      </button>
                    </div>
                  </div>

                  {runMode === "fixed" ? (
                    <div className="sm:col-span-7 flex flex-col gap-1">
                      <div className="flex items-center justify-between">
                        <label className="text-xs font-medium text-[#A3A3A3]">
                          Set size
                        </label>
                        <div className="flex items-center gap-1">
                          {[6, 20, 50, 100].map((quickN) => (
                            <button
                              key={quickN}
                              type="button"
                              onClick={() => setTargetCount(quickN)}
                              className={cn(
                                "rounded px-1.5 py-0.5 font-mono-tech text-[10px] cursor-pointer",
                                targetCount === quickN
                                  ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                                  : "bg-[#262626] text-[#A3A3A3] hover:text-[#F5F5F5]"
                              )}
                            >
                              {quickN}
                            </button>
                          ))}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setTargetCount((c) => Math.max(1, c - 1))}
                          className="flex size-9 items-center justify-center rounded-md border border-[#2E2E2E] bg-[#262626] text-[#F5F5F5] hover:border-[#404040] cursor-pointer"
                        >
                          −
                        </button>
                        <input
                          type="number"
                          min={1}
                          value={targetCount}
                          onChange={(e) =>
                            setTargetCount(
                              e.target.value === ""
                                ? ("" as unknown as number)
                                : Number(e.target.value)
                            )
                          }
                          onBlur={() =>
                            setTargetCount((c) =>
                              Math.max(1, Math.round(Number(c) || 6))
                            )
                          }
                          className="h-9 flex-1 rounded-md border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-sm font-semibold text-[#F5F5F5]"
                        />
                        <button
                          type="button"
                          onClick={() => setTargetCount((c) => Math.max(1, Number(c) || 0) + 1)}
                          className="flex size-9 items-center justify-center rounded-md border border-[#2E2E2E] bg-[#262626] text-[#F5F5F5] hover:border-[#404040] cursor-pointer"
                        >
                          +
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="sm:col-span-7 flex flex-col gap-1">
                      <label className="text-xs font-medium text-[#A3A3A3]">
                        Per wave / session cap
                      </label>
                      <div className="grid grid-cols-2 gap-1.5">
                        <input
                          type="number"
                          min={1}
                          value={batchSize}
                          onChange={(e) =>
                            setBatchSize(
                              Math.max(1, Number(e.target.value) || 4)
                            )
                          }
                          title="Images per wave"
                          className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-2.5 text-center font-mono-tech text-xs text-[#F5F5F5]"
                        />
                        <input
                          type="number"
                          min={2}
                          value={sessionCap}
                          onChange={(e) =>
                            setSessionCap(
                              Math.max(2, Number(e.target.value) || 20)
                            )
                          }
                          title="Session cap"
                          className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-2.5 text-center font-mono-tech text-xs text-[#F5F5F5]"
                        />
                      </div>
                    </div>
                  )}
                </div>
              </div>

              {/* Engine, Chrome Slot & Format */}
              <div className="p-4 sm:p-5 flex flex-col gap-3.5">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
                  <div className="sm:col-span-7 flex flex-col gap-1">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Generation model
                    </label>
                    <Select
                      value={selectedModel}
                      onValueChange={(v) => v && setSelectedModel(v)}
                    >
                      <SelectTrigger className="h-9 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {providers.map((p) => (
                          <SelectItem key={p.id} value={p.id}>
                            <span className="inline-flex items-center gap-2">
                              <BrandIcon
                                name={p.engine.replace("_api", "")}
                                size={14}
                              />
                              <span>{p.label}</span>
                            </span>
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="sm:col-span-5 flex flex-col gap-1">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Metadata language
                    </label>
                    <Select
                      value={metadataLanguage}
                      onValueChange={(v) => v && setMetadataLanguage(v)}
                    >
                      <SelectTrigger className="h-9 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {metadataLanguages.map((lang) => (
                          <SelectItem key={lang} value={lang}>
                            {lang}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                {selectedModel.startsWith("chrome-cdp/") && (
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Chrome CDP slot
                    </label>
                    <Select
                      value={String(preferredCdpSlot)}
                      onValueChange={(v) => setPreferredCdpSlot(Number(v) || 0)}
                    >
                      <SelectTrigger className="h-8 w-56 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="0">Auto (next free slot)</SelectItem>
                        {(cdpSlots.length > 0
                          ? cdpSlots
                          : [
                              {
                                slot_id: 1,
                                port: 9222,
                                label: "Slot 1",
                                enabled: true,
                                connected: false,
                                open_engines: [] as string[],
                                active_job_id: null,
                                active_generation_id: null,
                              },
                            ]
                        ).map((s) => (
                          <SelectItem key={s.slot_id} value={String(s.slot_id)}>
                            {`Slot #${s.slot_id} (:${s.port}) — ${
                              s.enabled
                                ? s.connected
                                  ? "Online"
                                  : "Standby"
                                : s.connected
                                  ? "Paused"
                                  : "Off"
                            }`}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                )}

                <div className="flex flex-col gap-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-[#A3A3A3]">
                      Image format
                    </span>
                    <span className="font-mono-tech text-[11px] text-[#A3A3A3]">
                      .{extPreview}
                    </span>
                  </div>
                  <div className="grid grid-cols-4 gap-1.5">
                    {EXPORT_IMAGE_FORMAT_OPTIONS.filter((fmt) =>
                      supportedImageFormats.includes(fmt.id)
                    ).map((fmt) => {
                      const active = exportImageFormat === fmt.id
                      return (
                        <button
                          key={fmt.id}
                          type="button"
                          onClick={() => setExportImageFormat(fmt.id)}
                          title={fmt.description}
                          className={cn(
                            "rounded-md border py-1.5 px-2 text-center text-xs font-medium transition-colors duration-150 cursor-pointer",
                            active
                              ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                              : "border-[#2E2E2E] bg-[#171717] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
                          )}
                        >
                          {fmt.label}
                        </button>
                      )
                    })}
                  </div>
                </div>
              </div>

              {/* CSV Mode + Folder + Live Contract */}
              <div className="p-4 sm:p-5 flex flex-col gap-3.5">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold text-[#F5F5F5]">
                      Picassy export mode
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      {metadataExportMode === "csv"
                        ? includePromptCsv
                          ? "Writes 8-column pin-import.csv (+prompt)"
                          : "Writes 7-column pin-import.csv (no prompt)"
                        : "Images only — skips metadata generation"}
                    </p>
                  </div>
                  <div className="flex items-center rounded-md border border-[#2E2E2E] bg-[#171717] p-0.5 shrink-0">
                    {(
                      [
                        ["csv", "CSV + images"],
                        ["none", "Images only"],
                      ] as const
                    ).map(([mKey, mLabel]) => {
                      const active = metadataExportMode === mKey
                      return (
                        <button
                          key={mKey}
                          type="button"
                          onClick={() => setMetadataExportMode(mKey)}
                          className={cn(
                            "rounded px-2.5 py-1 text-xs font-medium transition-colors duration-150 cursor-pointer",
                            active
                              ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                              : "text-[#A3A3A3] hover:text-[#F5F5F5]"
                          )}
                        >
                          {mLabel}
                        </button>
                      )
                    })}
                  </div>
                </div>

                {metadataExportMode !== "none" && (
                  <>
                    {/* Standalone Prompt Column Export Control (Task 3: Separated from SEO AI Router) */}
                    <div className="rounded-md border border-[#383838] bg-[#171717] p-3 flex flex-col gap-2">
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-xs font-semibold text-[#FAFAFA]">
                            Xuất cột Prompt (Tách riêng)
                          </p>
                          <p className="text-[11px] text-[#8A8A8A]">
                            {includePromptCsv
                              ? "Đang BẬT — Xuất đủ 8 cột (có cột prompt tạo ảnh)"
                              : "Đang TẮT — Chỉ xuất 7 cột (bỏ hẳn cột prompt khỏi CSV)"}
                          </p>
                        </div>
                      </div>
                      <div className="grid grid-cols-2 rounded-md border border-[#2E2E2E] bg-[#121212] p-0.5">
                        <button
                          type="button"
                          onClick={() => {
                            restoredIncludePromptRef.current = true
                            setIncludePromptCsv(false)
                          }}
                          className={cn(
                            "rounded py-1.5 px-2 text-xs font-medium transition-colors cursor-pointer",
                            !includePromptCsv
                              ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                              : "text-[#8A8A8A] hover:text-[#F5F5F5]"
                          )}
                        >
                          TẮT (7 cột · Không prompt)
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            restoredIncludePromptRef.current = true
                            setIncludePromptCsv(true)
                          }}
                          className={cn(
                            "rounded py-1.5 px-2 text-xs font-medium transition-colors cursor-pointer",
                            includePromptCsv
                              ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                              : "text-[#8A8A8A] hover:text-[#F5F5F5]"
                          )}
                        >
                          BẬT (8 cột · Có prompt)
                        </button>
                      </div>
                    </div>

                    {/* Picassy SEO Title/Desc/Alt Router (Independent from Prompt column) */}
                    <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3 flex flex-col gap-2.5">
                      <div className="flex items-center justify-between gap-3">
                        <div className="min-w-0">
                          <p className="text-xs font-medium text-[#F5F5F5]">
                            Viết Title &amp; Description SEO ({settings?.metadata_provider || "auto"})
                          </p>
                          <p className="text-[11px] text-[#737373]">
                            Sentence-case description &amp; alt text, Title-Case Title
                          </p>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            onClick={() => setShowCaptionEditor((v) => !v)}
                            className="text-[11px] font-medium text-[#F5F5F5] hover:underline cursor-pointer"
                          >
                            {showCaptionEditor ? "Hide rules" : "SEO rules"}
                          </button>
                          <Switch
                            checked={useAiCaptionPrompt}
                            onCheckedChange={setUseAiCaptionPrompt}
                          />
                        </div>
                      </div>

                      {showCaptionEditor && (
                        <div className="flex flex-col gap-2 border-t border-[#2E2E2E] pt-2.5">
                          <div className="flex flex-wrap items-center gap-1">
                            {captionStylePresets.map((cp) => (
                              <button
                                key={cp.id}
                                type="button"
                                onClick={() => setCaptionPrompt(cp.prompt)}
                                className="rounded border border-[#2E2E2E] bg-[#262626] px-2 py-0.5 text-[10px] text-[#A3A3A3] hover:text-[#F5F5F5] cursor-pointer"
                              >
                                {cp.label}
                              </button>
                            ))}
                          </div>
                          <textarea
                            rows={2}
                            value={captionPrompt}
                            onChange={(e) => setCaptionPrompt(e.target.value)}
                            className="w-full rounded border border-[#2E2E2E] bg-[#121212] p-2 text-xs text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                          />
                        </div>
                      )}
                    </div>
                  </>
                )}

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Export root folder
                  </label>
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={exportRootDir}
                      onChange={(e) => setExportRootDir(e.target.value)}
                      onBlur={() => {
                        if (
                          exportRootDir.trim() &&
                          exportRootDir.trim() !== settings?.export_root_dir
                        ) {
                          onSaveExportRoot(exportRootDir.trim())
                        }
                      }}
                      placeholder="./exports/<YYYY-MM-DD_HHMMSS_slug>/"
                      className="h-9 flex-1 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5] placeholder:text-[#737373] outline-none focus:border-[#A3A3A3]"
                    />
                    <button
                      type="button"
                      onClick={async () => {
                        const chosen = await onPickExportFolder()
                        if (chosen) setExportRootDir(chosen)
                      }}
                      className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-md border border-[#383838] bg-[#262626] px-3 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                      title="Select export root folder in Finder"
                    >
                      <FolderOpen size={14} />
                      Browse…
                    </button>
                  </div>
                </div>

                <div className="rounded-md border border-[#2E2E2E] bg-[#121212] px-3 py-2.5 font-mono-tech text-[11px] text-[#A3A3A3] space-y-0.5">
                  <div className="flex items-center justify-between text-[#F5F5F5]">
                    <span className="truncate">
                      exports/…_{kwSlug.slice(0, 18)}/
                    </span>
                    <span className="text-[10px] text-[#A3A3A3]">{category}</span>
                  </div>
                  <p className="text-[10px] text-[#737373] truncate">
                    Tag: &quot;{cleanTitleKw}&quot; · {sampleFile1}.{extPreview},{" "}
                    {sampleFile2}.{extPreview}
                    {metadataExportMode === "csv"
                      ? includePromptCsv
                        ? " + pin-import.csv (8-col +prompt)"
                        : " + pin-import.csv (7-col no prompt)"
                      : ""}
                  </p>
                </div>
              </div>

              {/* Primary White Button & Secondary Button */}
              <div className="p-4 sm:p-5 flex flex-col gap-2.5 bg-[#191919]">
                {editingJob ? (
                  <>
                    <StudioButton
                      variant="primary"
                      disabled={!theme.trim() || submitting || Boolean(referenceUnsupported)}
                      loading={submitting}
                      onClick={() => handleSubmit(false)}
                      icon={<ListChecks size={14} weight="bold" />}
                      className="h-10 w-full text-xs sm:text-sm"
                    >
                      Save changes &amp; review plan (#{editingJob.id})
                    </StudioButton>

                    <StudioButton
                      variant="secondary"
                      disabled={!theme.trim() || submitting || Boolean(referenceUnsupported)}
                      loading={submitting}
                      onClick={() => handleSubmit(true)}
                      icon={<Play size={14} weight="fill" />}
                      className="h-9 w-full"
                    >
                      Save &amp; start run now
                    </StudioButton>

                    <button
                      type="button"
                      disabled={!theme.trim() || submitting || Boolean(referenceUnsupported)}
                      onClick={() => handleSubmit(false, true)}
                      className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-md border border-[#2E2E2E] bg-[#171717] text-xs text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5] cursor-pointer"
                    >
                      <Copy size={12} />
                      Clone as brand-new set
                    </button>
                  </>
                ) : (
                  <>
                    <StudioButton
                      variant="primary"
                      disabled={!theme.trim() || submitting || Boolean(referenceUnsupported)}
                      loading={submitting}
                      onClick={() => setPreflightOpen(true)}
                      icon={<Play size={14} weight="fill" />}
                      className="h-10 w-full text-xs sm:text-sm"
                    >
                      Plan &amp; start run (
                      {runMode === "fixed" ? `${targetCount} shots` : `${batchSize}/wave`})
                    </StudioButton>

                    <StudioButton
                      variant="secondary"
                      disabled={!theme.trim() || submitting || Boolean(referenceUnsupported)}
                      loading={submitting}
                      onClick={() => handleSubmit(false)}
                      icon={<ListChecks size={14} />}
                      className="h-9 w-full"
                    >
                      Review variation plan first (Step 2)
                    </StudioButton>
                  </>
                )}
              </div>
            </div>
          </StudioPanel>

          {recentJobs.length > 0 && (
            <StudioPanel title="Recent sets">
              <div className="flex flex-col divide-y divide-[#2E2E2E] -my-2">
                {recentJobs.slice(0, 4).map((job) => (
                  <div
                    key={job.id}
                    className="flex items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-semibold text-[#F5F5F5]">
                        <span className="mr-1 font-mono-tech text-[#737373]">
                          #{job.id}
                        </span>
                        {job.theme}
                      </p>
                      <p className="font-mono-tech text-[10px] text-[#737373]">
                        {job.counts.completed}/{job.counts.total} saved ·{" "}
                        {job.aspect_ratio_weights &&
                        Object.keys(job.aspect_ratio_weights).length > 1
                          ? `Mix ${Object.keys(job.aspect_ratio_weights).join("/")}`
                          : job.aspect_ratio}{" "}
                        · {(job.metadata_export_mode || "csv").toUpperCase()}
                      </p>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => onSelectJob(job, "plan")}
                        className="rounded border border-[#2E2E2E] bg-[#262626] px-2 py-1 text-[11px] text-[#A3A3A3] hover:text-[#F5F5F5] cursor-pointer"
                      >
                        Plan
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          onSelectJob(
                            job,
                            job.counts.completed > 0 ? "gallery" : "run"
                          )
                        }
                        className="rounded bg-[#FAFAFA] px-2 py-1 text-[11px] font-semibold text-[#121212] hover:bg-[#E5E5E5] cursor-pointer"
                      >
                        {job.counts.completed > 0 ? "Gallery" : "Run"}
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteJob(job.id, false)}
                        title={`Delete set #${job.id}`}
                        className="flex size-6 items-center justify-center rounded text-[#737373] hover:bg-[#EF4444]/15 hover:text-[#FCA5A5] cursor-pointer"
                      >
                        <Trash size={12} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </StudioPanel>
          )}
        </div>
      </div>

      <ExternalAiImportDialog
        open={showImportDialog}
        onOpenChange={setShowImportDialog}
        theme={theme}
        basePrompt={basePrompt}
        targetCount={runMode === "continuous" ? sessionCap : targetCount}
        metadataLanguage={metadataLanguage}
        category={category}
        realismMode={realismMode}
        onApplyImported={(data, opts) =>
          applyAxesSuggestionResult(data, opts.applyMetaFields)
        }
      />

      <ReferenceProfileEditorDialog
        open={Boolean(editingProfileModeId)}
        modeId={editingProfileModeId}
        activeProfile={
          editingProfileModeId ? referenceProfiles?.[editingProfileModeId] || null : null
        }
        factoryProfile={
          editingProfileModeId
            ? factoryReferenceProfiles?.[editingProfileModeId] || null
            : null
        }
        onClose={() => setEditingProfileModeId(null)}
        onSaveModeOverride={handleSaveSingleProfileOverride}
        onResetModeToFactory={handleResetSingleProfileToFactory}
      />

      {/* 1-Second Pre-Flight Summary Check before direct Start Run */}
      <Dialog open={preflightOpen} onOpenChange={setPreflightOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Quick check before starting run</DialogTitle>
            <DialogDescription className="text-xs text-[#A3A3A3]">
              Verify your key settings below so you never launch with the wrong category,
              aspect ratio, or reference mode.
            </DialogDescription>
          </DialogHeader>

          <div className="mt-2 divide-y divide-[#262626] rounded-md border border-[#2E2E2E] bg-[#121212] text-xs">
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Theme &amp; Tag</span>
              <span className="font-semibold text-[#F5F5F5] truncate max-w-[260px]">
                {theme.trim()} ({cleanTitleKw})
              </span>
            </div>
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Category &amp; Realism</span>
              <span className="rounded bg-[#262626] px-2 py-0.5 font-semibold text-[#FAFAFA]">
                {category} ·{" "}
                {REALISM_MODE_OPTIONS.find((r) => r.id === realismMode)?.label ||
                  realismMode}
              </span>
            </div>
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Subject focus</span>
              <span className="font-mono-tech font-semibold text-[#FAFAFA]">
                {subjectFocus === "weighted_mix"
                  ? `Mix ${subjectFocusWeights.hero_spotlight}% Hero / ${subjectFocusWeights.balanced}% Bal / ${subjectFocusWeights.detail_flatlay}% Det`
                  : SUBJECT_FOCUS_OPTIONS.find((s) => s.id === subjectFocus)
                      ?.label || subjectFocus}
              </span>
            </div>
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Aspect ratio &amp; Count</span>
              <span className="font-mono-tech font-semibold text-[#FAFAFA]">
                {multiRatioEnabled && Object.keys(aspectRatioWeights).length > 1
                  ? `Mix ${Object.entries(normalizeRatioWeightsTo100(aspectRatioWeights, supportedRatios))
                      .map(([k, v]) => `${v}% ${k}`)
                      .join(" / ")}`
                  : aspectRatio}{" "}
                ·{" "}
                {runMode === "fixed"
                  ? `${targetCount} shots`
                  : `Continuous (${batchSize}/wave, cap ${sessionCap})`}
              </span>
            </div>
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Source &amp; Ref mode</span>
              <span className="font-medium text-[#F5F5F5] text-right">
                {referenceMode === "prompt_only"
                  ? "Pure prompt (no reference images)"
                  : referenceMode === "ref_to_prompt"
                    ? `${selectedRefIds.length === 0 && reverseConfig.auto_discover_refs ? (reverseConfig.unique_ref_per_shot !== false ? "Full-Auto 1:1 Ref (:9226 + Muse Sheet)" : "Full-Auto Ref (:9226 + Muse Sheet)") : `${selectedRefIds.length} ref(s)`} → Ref → Prompt (${reverseConfig.engine} · ${reverseConfig.preset}${reverseConfig.mix_variation_axes ? " + axes" : ""})`
                    : `${selectedRefIds.length} ref(s) · ${
                      referenceProfiles?.[referenceStrength]?.label ||
                      REFERENCE_STRENGTH_OPTIONS.find((o) => o.id === referenceStrength)
                        ?.label ||
                      referenceStrength
                    } · ${
                      CARRIER_OVERRIDE_OPTIONS.find((c) => c.id === carrierOverride)
                        ?.shortLabel || "Auto"
                    }`}
              </span>
            </div>
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Style preset</span>
              <span className="text-[#D4D4D4]">{activePresetLabel}</span>
            </div>
            <div className="flex items-center justify-between px-3.5 py-2">
              <span className="text-[#A3A3A3]">Chrome slot &amp; Export</span>
              <span className="font-mono-tech text-[#D4D4D4]">
                {preferredCdpSlot > 0 ? `Slot #${preferredCdpSlot}` : "Auto slot"} ·{" "}
                {exportImageFormat.toUpperCase()} ·{" "}
                {metadataExportMode === "csv"
                  ? includePromptCsv
                    ? "pin-import.csv (8-col +prompt)"
                    : "pin-import.csv (7-col no prompt)"
                  : "Images only"}
              </span>
            </div>
          </div>

          <div className="mt-3 flex items-center justify-between gap-2">
            <StudioButton
              variant="secondary"
              onClick={() => setPreflightOpen(false)}
            >
              ← Back to edit
            </StudioButton>
            <div className="flex items-center gap-2">
              <StudioButton
                variant="secondary"
                loading={submitting}
                onClick={() => handleSubmit(false)}
                icon={<ListChecks size={14} />}
              >
                Inspect prompts first
              </StudioButton>
              <StudioButton
                variant="primary"
                loading={submitting}
                onClick={() => handleSubmit(true)}
                icon={<Play size={14} weight="fill" />}
              >
                Confirm &amp; start run
              </StudioButton>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
