import * as React from "react"
import {
  TerminalWindow,
  FloppyDisk,
  FolderOpen,
  Key,
  Trash,
  ShieldCheck,
  ArrowsClockwise,
  Plus,
  X,
  UploadSimple,
  Tag,
} from "@phosphor-icons/react"
import { StudioPanel, StudioButton, StudioBadge } from "@/components/shared/StudioPrimitives"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import {
  fetchTagTaxonomyStats,
  syncAllJobsPromptCsv,
  testMetadataWriter,
  uploadTagTaxonomyCsv,
  type CdpSlotStatus,
  type CdpStatus,
  type FilenameStyle,
  type IncludePromptPolicy,
  type MetadataProviderType,
  type MetadataSampleRow,
  type MetadataVisionMode,
  type PinterestAutoCurateEngine,
  type PinterestCdpStatus,
  type ProviderModel,
  type RealismFinishPreset,
  type StudioSettings,
  type TagTaxonomyStats,
} from "@/services/studioApi"
import { cn } from "@/lib/utils"

type CdpSlotConfig = {
  slot_id: number
  port: number
  label: string
  enabled: boolean
}

const DEFAULT_PICASSY_CATEGORIES = [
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

const DEFAULT_SLOTS: CdpSlotConfig[] = [
  { slot_id: 1, port: 9222, label: "Slot 1 (Master)", enabled: true },
  { slot_id: 2, port: 9223, label: "Slot 2", enabled: false },
  { slot_id: 3, port: 9224, label: "Slot 3", enabled: false },
  { slot_id: 4, port: 9225, label: "Slot 4", enabled: false },
]

export interface SettingsPanelProps {
  settings: StudioSettings | null
  providers: ProviderModel[]
  cdp: CdpStatus | null
  cdpSlots?: CdpSlotStatus[]
  pinterestCdp?: PinterestCdpStatus | null
  picassyCategories?: string[]
  aspectRatios: string[]
  metadataLanguages: string[]
  onSaveSettings: (updates: Partial<StudioSettings>) => Promise<void>
  onPickExportFolder: () => Promise<string | null>
  onLaunchCdp: (engine?: string, forceRestart?: boolean, slotId?: number) => Promise<void>
  onLaunchPinterestCdp?: (forceRestart?: boolean) => Promise<void>
  onResetWorkspace: (opts: {
    clear_references: boolean
    delete_exports: boolean
  }) => Promise<void>
}

export function SettingsPanel({
  settings,
  providers,
  cdp,
  cdpSlots = [],
  pinterestCdp = null,
  picassyCategories = DEFAULT_PICASSY_CATEGORIES,
  aspectRatios,
  metadataLanguages,
  onSaveSettings,
  onPickExportFolder,
  onLaunchCdp,
  onLaunchPinterestCdp,
  onResetWorkspace,
}: SettingsPanelProps) {
  const [form, setRawForm] = React.useState<StudioSettings>({
    default_model: settings?.default_model || "chrome-cdp/gemini",
    default_target_count: settings?.default_target_count || 6,
    default_batch_size: settings?.default_batch_size || 4,
    default_session_cap: settings?.default_session_cap || 20,
    default_aspect_ratio: settings?.default_aspect_ratio || "1:1",
    default_metadata_language: settings?.default_metadata_language || "English",
    default_metadata_export_mode:
      settings?.default_metadata_export_mode || "csv",
    default_include_prompt_policy:
      settings?.default_include_prompt_policy || "auto_ai_prompts",
    prompt_csv_categories: settings?.prompt_csv_categories || ["AI Prompts"],
    default_filename_style: settings?.default_filename_style || "picassy_slug",
    default_caption_prompt: settings?.default_caption_prompt || "",
    use_ai_caption_prompt: settings?.use_ai_caption_prompt ?? true,
    metadata_provider: settings?.metadata_provider || "auto",
    metadata_model: settings?.metadata_model || "gemini-3.1-flash-lite-preview",
    metadata_api_base_url: settings?.metadata_api_base_url || "",
    metadata_api_key: "",
    metadata_vision_mode: settings?.metadata_vision_mode || "thumbnail_512",
    picassy_categories:
      settings?.picassy_categories ||
      picassyCategories ||
      DEFAULT_PICASSY_CATEGORIES,
    tag_mapping_enabled: settings?.tag_mapping_enabled ?? true,
    tag_mapping_max_tags: settings?.tag_mapping_max_tags ?? 5,
    tag_mapping_keep_primary: settings?.tag_mapping_keep_primary ?? true,
    tag_mapping_ai_rerank: settings?.tag_mapping_ai_rerank ?? true,
    cdp_slots: settings?.cdp_slots || DEFAULT_SLOTS,
    allow_shared_job_multi_slot: settings?.allow_shared_job_multi_slot ?? true,
    pinterest_cdp_enabled: settings?.pinterest_cdp_enabled ?? true,
    pinterest_cdp_port: settings?.pinterest_cdp_port ?? 9226,
    pinterest_auto_curate_engine: settings?.pinterest_auto_curate_engine || "muse_cdp",
    optimize_prompt_english: settings?.optimize_prompt_english ?? true,
    default_realism_mode: settings?.default_realism_mode || "real_world",
    natural_sensor_grain: settings?.natural_sensor_grain ?? true,
    realism_finish_preset: settings?.realism_finish_preset || "natural_matte",
    realism_finish_strength: settings?.realism_finish_strength ?? 1.0,
    remove_watermark: settings?.remove_watermark ?? true,
    fresh_chat_per_turn: settings?.fresh_chat_per_turn ?? true,
    max_turn_retries: settings?.max_turn_retries ?? 2,
    cdp_recycle_tab_interval: settings?.cdp_recycle_tab_interval ?? 20,
    reference_similarity_check: settings?.reference_similarity_check ?? true,
    drop_ref_on_similarity_retry: settings?.drop_ref_on_similarity_retry ?? false,
    export_root_dir: settings?.export_root_dir || "",
    export_image_format: settings?.export_image_format || "original",
    max_concurrency: settings?.max_concurrency || 1,
    dhash_warning_threshold: settings?.dhash_warning_threshold || 6,
    gemini_api_key: "",
    openai_api_key: "",
    pinterest_access_token: "",
  })

  const isDirtyRef = React.useRef(false)
  const hasHydratedOnceRef = React.useRef(Boolean(settings))
  const setForm: React.Dispatch<React.SetStateAction<StudioSettings>> =
    React.useCallback((action) => {
      isDirtyRef.current = true
      setRawForm(action)
    }, [])
  const updateForm = setForm

  const [saving, setSaving] = React.useState(false)
  const [syncingPromptCsv, setSyncingPromptCsv] = React.useState(false)
  const [syncPromptNote, setSyncPromptNote] = React.useState<string | null>(null)
  const [testingMeta, setTestingMeta] = React.useState(false)
  const [metaTestResult, setMetaTestResult] = React.useState<{
    source_label: string
    used_ai_api: boolean
    samples: MetadataSampleRow[]
  } | null>(null)
  const [metaTestError, setMetaTestError] = React.useState<string | null>(null)
  const [launchingSlotId, setLaunchingSlotId] = React.useState<number | null>(null)
  const [launchingPinCdp, setLaunchingPinCdp] = React.useState(false)
  const [newCategoryInput, setNewCategoryInput] = React.useState("")
  const [taxonomyStats, setTaxonomyStats] = React.useState<TagTaxonomyStats | null>(null)
  const [uploadingCsv, setUploadingCsv] = React.useState(false)
  const [csvUploadNote, setCsvUploadNote] = React.useState<string | null>(null)
  const csvInputRef = React.useRef<HTMLInputElement | null>(null)
  const [clearRefs, setClearRefs] = React.useState(false)

  React.useEffect(() => {
    fetchTagTaxonomyStats()
      .then(setTaxonomyStats)
      .catch(() => {})
  }, [])

  const handleUploadTaxonomyFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ""
    if (!file) return
    setUploadingCsv(true)
    setCsvUploadNote(null)
    try {
      const stats = await uploadTagTaxonomyCsv(file)
      setTaxonomyStats(stats)
      setCsvUploadNote(
        `Đã nạp ${stats.clean_tags.toLocaleString()} tag sạch từ "${file.name}" (đã lọc ${stats.filtered_noise} tag nhiễu).`
      )
    } catch (err) {
      setCsvUploadNote(
        err instanceof Error ? err.message : "Upload CSV tag thất bại."
      )
    } finally {
      setUploadingCsv(false)
    }
  }
  const [deleteExports, setDeleteExports] = React.useState(false)
  const [resetting, setResetting] = React.useState(false)

  // Hydrate only when form has no unsaved edits — background 1.8s/10s polls NEVER wipe user typing!
  React.useEffect(() => {
    if (!settings) return
    if (!hasHydratedOnceRef.current || !isDirtyRef.current) {
      hasHydratedOnceRef.current = true
      setRawForm((prev) => ({
        ...prev,
        ...settings,
        prompt_csv_categories:
          settings.prompt_csv_categories ?? prev.prompt_csv_categories ?? ["AI Prompts"],
        cdp_slots: settings.cdp_slots || prev.cdp_slots || DEFAULT_SLOTS,
        allow_shared_job_multi_slot:
          settings.allow_shared_job_multi_slot ??
          prev.allow_shared_job_multi_slot ??
          true,
        picassy_categories:
          settings.picassy_categories ||
          prev.picassy_categories ||
          DEFAULT_PICASSY_CATEGORIES,
        // Keep secret inputs empty unless user is actively typing a replacement key
        gemini_api_key: "",
        openai_api_key: "",
        pinterest_access_token: "",
        metadata_api_key: "",
      }))
    }
  }, [settings])

  const clampNum = (val: unknown, min: number, max: number, fallback: number) => {
    const n = Number(val)
    if (!Number.isFinite(n) || String(val).trim() === "") return fallback
    return Math.max(min, Math.min(max, Math.round(n)))
  }

  const handleSave = async () => {
    setSaving(true)
    const normalizedForm: StudioSettings = {
      ...form,
      default_target_count: Math.max(1, Math.round(Number(form.default_target_count) || 6)),
      default_batch_size: Math.max(1, Math.round(Number(form.default_batch_size) || 4)),
      default_session_cap: Math.max(2, Math.round(Number(form.default_session_cap) || 20)),
      max_turn_retries: clampNum(form.max_turn_retries, 0, 4, 2),
      cdp_recycle_tab_interval: clampNum(form.cdp_recycle_tab_interval, 5, 100, 20),
      dhash_warning_threshold: clampNum(form.dhash_warning_threshold, 1, 16, 6),
      realism_finish_strength: Math.max(
        0.3,
        Math.min(1.8, Math.round((Number(form.realism_finish_strength) || 1.0) * 10) / 10)
      ),
    }
    try {
      await onSaveSettings(normalizedForm)
      isDirtyRef.current = false
      setRawForm((prev) => ({
        ...prev,
        ...normalizedForm,
        gemini_api_key: "",
        openai_api_key: "",
        pinterest_access_token: "",
        metadata_api_key: "",
      }))
    } finally {
      setSaving(false)
    }
  }

  const handleClearSecretKey = async (
    keyName:
      | "gemini_api_key"
      | "openai_api_key"
      | "pinterest_access_token"
      | "metadata_api_key"
  ) => {
    setSaving(true)
    try {
      await onSaveSettings({ [keyName]: "__CLEAR__" } as Partial<StudioSettings>)
      setRawForm((prev) => ({ ...prev, [keyName]: "" }))
    } finally {
      setSaving(false)
    }
  }

  const handleTogglePromptCategory = (cat: string) => {
    const cur = form.prompt_csv_categories || ["AI Prompts"]
    const exists = cur.some((c) => c.toLowerCase() === cat.toLowerCase())
    const next = exists
      ? cur.filter((c) => c.toLowerCase() !== cat.toLowerCase())
      : [...cur, cat]
    updateForm((f) => ({ ...f, prompt_csv_categories: next }))
  }

  const handleSyncDiskPromptCsv = async () => {
    setSyncingPromptCsv(true)
    setSyncPromptNote(null)
    try {
      await onSaveSettings({
        default_include_prompt_policy: form.default_include_prompt_policy,
        prompt_csv_categories: form.prompt_csv_categories || ["AI Prompts"],
      })
      const res = await syncAllJobsPromptCsv(true)
      setSyncPromptNote(
        `Đã đồng bộ ${res.scanned_jobs} bộ ảnh (ghi lại ${res.rewritten_csvs} file pin-import.csv trên ổ cứng theo đúng quy tắc Category).`
      )
    } catch (err) {
      setSyncPromptNote(
        err instanceof Error ? err.message : "Không thể đồng bộ CSV."
      )
    } finally {
      setSyncingPromptCsv(false)
    }
  }

  const handleTestMetadataWriter = async () => {
    setTestingMeta(true)
    setMetaTestError(null)
    try {
      const res = await testMetadataWriter({
        primary_tag: "Chunky Knit Sweater",
        category: "Fashions",
        metadata_language: form.default_metadata_language || "English",
        settings_override: form,
      })
      setMetaTestResult(res)
    } catch (err) {
      setMetaTestError(
        err instanceof Error ? err.message : "Test metadata writer failed."
      )
    } finally {
      setTestingMeta(false)
    }
  }

  const defaultSlotEngine = React.useMemo(() => {
    const modelId = form.default_model || settings?.default_model || ""
    if (modelId.startsWith("chrome-cdp/")) {
      return modelId.split("/")[1] || "gemini"
    }
    return "gemini"
  }, [form.default_model, settings?.default_model])

  const handleLaunchSlot = async (
    slotId = 1,
    forceRestart = false,
    engine = defaultSlotEngine
  ) => {
    setLaunchingSlotId(slotId)
    try {
      await onLaunchCdp(engine, forceRestart, slotId)
    } finally {
      setLaunchingSlotId(null)
    }
  }

  const handleToggleSlotEnabled = async (slotId: number, checked: boolean) => {
    const nextSlots = (form.cdp_slots || DEFAULT_SLOTS).map((item) =>
      item.slot_id === slotId ? { ...item, enabled: checked } : item
    )
    setForm((f) => ({ ...f, cdp_slots: nextSlots }))
    setLaunchingSlotId(slotId)
    try {
      await onSaveSettings({ cdp_slots: nextSlots })
    } finally {
      setLaunchingSlotId(null)
    }
  }

  const handleLaunchPinBrowser = async (forceRestart = false) => {
    if (!onLaunchPinterestCdp) return
    setLaunchingPinCdp(true)
    try {
      await onLaunchPinterestCdp(forceRestart)
    } finally {
      setLaunchingPinCdp(false)
    }
  }

  const handleAddCategory = () => {
    const cleaned = newCategoryInput.trim()
    if (!cleaned) return
    const existing = form.picassy_categories || DEFAULT_PICASSY_CATEGORIES
    if (existing.some((c) => c.toLowerCase() === cleaned.toLowerCase())) {
      setNewCategoryInput("")
      return
    }
    updateForm((f) => ({ ...f, picassy_categories: [...existing, cleaned] }))
    setNewCategoryInput("")
  }

  const handleRemoveCategory = (cat: string) => {
    const existing = form.picassy_categories || DEFAULT_PICASSY_CATEGORIES
    if (existing.length <= 1) return
    updateForm((f) => ({
      ...f,
      picassy_categories: existing.filter((c) => c !== cat),
    }))
  }

  const handleReset = async () => {
    setResetting(true)
    try {
      await onResetWorkspace({
        clear_references: clearRefs,
        delete_exports: deleteExports,
      })
    } finally {
      setResetting(false)
    }
  }

  const isCdpOnline = Boolean(cdp?.connected || cdp?.online)

  return (
    <div className="flex flex-col gap-5">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#2E2E2E] pb-4">
        <div>
          <h1 className="text-xl sm:text-2xl font-semibold tracking-tight text-[#F5F5F5]">
            Settings
          </h1>
          <p className="mt-0.5 max-w-2xl text-xs sm:text-sm text-[#A3A3A3]">
            Manage Chrome CDP browser slots, Picassy categories, SEO metadata routing, and generation safety limits.
          </p>
        </div>

        <StudioButton
          variant="primary"
          loading={saving}
          onClick={handleSave}
          icon={<FloppyDisk size={15} />}
        >
          {saving ? "Saving…" : "Save settings"}
        </StudioButton>
      </div>

      {/* 2-Column Settings Sheet */}
      <StudioPanel noPadding>
        <div className="divide-y divide-[#2E2E2E]">
          {/* SECTION 1: Chrome CDP Multi-Slot Pool */}
          <div className="grid grid-cols-1 gap-6 p-5 sm:p-6 lg:grid-cols-12">
            <div className="lg:col-span-4 space-y-1.5">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Chrome CDP 4-slot pool
              </h2>
              <p className="text-xs leading-relaxed text-[#A3A3A3]">
                Run up to 4 isolated Chrome profiles (:9222–:9225) in parallel. Each running set locks to a single slot so one paused session never blocks the others.
              </p>
            </div>

            <div className="lg:col-span-8 flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {(form.cdp_slots || DEFAULT_SLOTS).map((slotCfg) => {
                  const live = cdpSlots.find((s) => s.slot_id === slotCfg.slot_id)
                  const online = Boolean(
                    live?.connected || (slotCfg.slot_id === 1 && isCdpOnline)
                  )
                  const isBusy = launchingSlotId === slotCfg.slot_id
                  return (
                    <div
                      key={slotCfg.slot_id}
                      className="flex flex-col gap-2.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-3"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0 flex-1">
                          <span className="font-mono-tech text-xs font-semibold text-[#D4D4D4]">
                            :{slotCfg.port}
                          </span>
                          <input
                            type="text"
                            value={slotCfg.label}
                            onChange={(e) =>
                              setForm((f) => ({
                                ...f,
                                cdp_slots: (f.cdp_slots || DEFAULT_SLOTS).map(
                                  (item) =>
                                    item.slot_id === slotCfg.slot_id
                                      ? { ...item, label: e.target.value }
                                      : item
                                ),
                              }))
                            }
                            className="h-7 min-w-0 flex-1 rounded border border-[#2E2E2E] bg-[#262626] px-2 text-xs text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                          />
                        </div>
                        <Switch
                          checked={slotCfg.enabled}
                          disabled={isBusy}
                          onCheckedChange={(checked) =>
                            handleToggleSlotEnabled(slotCfg.slot_id, checked)
                          }
                        />
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <StudioBadge
                          tone={
                            live?.active_job_id || (slotCfg.enabled && online)
                              ? "emerald"
                              : "neutral"
                          }
                          label={
                            live?.active_job_id
                              ? `Set #${live.active_job_id}`
                              : !slotCfg.enabled
                                ? online
                                  ? "Paused"
                                  : "Off"
                                : online
                                  ? "Online"
                                  : "Standby"
                          }
                        />
                        <div className="flex items-center gap-1.5">
                          <StudioButton
                            variant="secondary"
                            loading={isBusy}
                            onClick={() => handleLaunchSlot(slotCfg.slot_id, false)}
                            icon={<TerminalWindow size={12} />}
                            className="h-7 px-2.5 text-[11px]"
                          >
                            {online
                              ? slotCfg.enabled
                                ? "Focus"
                                : "Enable"
                              : "Launch"}
                          </StudioButton>
                          {online && (
                            <StudioButton
                              variant="secondary"
                              loading={isBusy}
                              onClick={() => handleLaunchSlot(slotCfg.slot_id, true)}
                              icon={<ArrowsClockwise size={12} />}
                              className="h-7 px-2 text-[11px]"
                              title={`Restart Chrome slot #${slotCfg.slot_id} (:${slotCfg.port})`}
                            >
                              Restart
                            </StudioButton>
                          )}
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>

              {/* Adaptive Shared-Job Multi-Slot Toggle (Instant Rollback to 1 Job = 1 Slot) */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[#2E2E2E] bg-[#171717] px-3.5 py-3">
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="text-xs font-semibold text-[#F5F5F5]">
                    Chia 1 Job cho nhiều Slot Muse song song
                  </div>
                  <p className="text-[11px] leading-relaxed text-[#8A8A8A]">
                    Khi chỉ có 1 Job (Auto Slot) chạy và có ≥2 Slot Muse online, cả 2 Slot cùng duyệt ref &amp; vẽ ảnh song song (~2× tốc độ). Tắt để quay về chế độ 1 Job = 1 Slot.
                  </p>
                </div>
                <Switch
                  checked={form.allow_shared_job_multi_slot ?? true}
                  onCheckedChange={(v) =>
                    updateForm((f) => ({ ...f, allow_shared_job_multi_slot: v }))
                  }
                />
              </div>

              {/* Dedicated Pinterest Ref Chrome (:9226) + Rollback Kill-Switch */}
              <div className="flex flex-col gap-3 rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      Pinterest Ref Browser (Isolated :{form.pinterest_cdp_port ?? 9226})
                    </span>
                    <StudioBadge
                      tone={pinterestCdp?.connected ? "emerald" : "neutral"}
                      label={pinterestCdp?.connected ? "Online" : "Standby"}
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <StudioButton
                      variant="secondary"
                      loading={launchingPinCdp}
                      onClick={() => handleLaunchPinBrowser(false)}
                      icon={<TerminalWindow size={12} />}
                      className="h-7 px-2.5 text-[11px]"
                    >
                      {pinterestCdp?.connected ? "Connected" : "Launch :9226"}
                    </StudioButton>
                    {pinterestCdp?.connected && (
                      <StudioButton
                        variant="secondary"
                        loading={launchingPinCdp}
                        onClick={() => handleLaunchPinBrowser(true)}
                        icon={<ArrowsClockwise size={12} />}
                        className="h-7 px-2 text-[11px]"
                      >
                        Restart
                      </StudioButton>
                    )}
                  </div>
                </div>
                <p className="text-[11px] leading-relaxed text-[#8A8A8A]">
                  Tách biệt hoàn toàn khỏi 4 slot AI (:9222–:9225) bằng profile riêng <code className="font-mono-tech text-[#D4D4D4]">chrome_pinterest_ref</code>. Tắt công tắc bên dưới để rollback tức thì về cơ chế tìm ref cũ.
                </p>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Bật CDP Pinterest</span>
                    <Switch
                      checked={form.pinterest_cdp_enabled ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, pinterest_cdp_enabled: v }))
                      }
                    />
                  </label>
                  <div className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-1.5 text-xs text-[#F5F5F5]">
                    <span>Port</span>
                    <input
                      type="number"
                      min={9000}
                      max={65000}
                      value={form.pinterest_cdp_port ?? 9226}
                      onChange={(e) =>
                        updateForm((f) => ({
                          ...f,
                          pinterest_cdp_port: clampNum(
                            Number(e.target.value),
                            9000,
                            65000,
                            9226
                          ),
                        }))
                      }
                      className="h-7 w-20 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>
                  <select
                    value={form.pinterest_auto_curate_engine || "muse_cdp"}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        pinterest_auto_curate_engine: e.target
                          .value as PinterestAutoCurateEngine,
                      }))
                    }
                    className="h-9 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                  >
                    <option value="muse_cdp">Curator: Muse CDP (0 API)</option>
                    <option value="vision_api">Curator: Vision API</option>
                    <option value="mechanical_only">Curator: Chỉ lọc cơ học</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default generation model
                  </label>
                  <Select
                    value={form.default_model}
                    onValueChange={(v) =>
                      v && setForm((f) => ({ ...f, default_model: v }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {providers.map((p) => (
                        <SelectItem key={p.id} value={p.id}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default metadata language
                  </label>
                  <Select
                    value={form.default_metadata_language}
                    onValueChange={(v) =>
                      v && setForm((f) => ({ ...f, default_metadata_language: v }))
                    }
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

              {/* CSV Tag Taxonomy Mapper (final_tag.csv) */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5 flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Tag size={14} className="text-[#F5F5F5]" />
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      100% Verbatim Sheet27 CSV Tag Mapper
                    </span>
                    {taxonomyStats?.exists ? (
                      <StudioBadge
                        tone="emerald"
                        label={`${taxonomyStats.clean_tags.toLocaleString()} / ${taxonomyStats.total_rows.toLocaleString()} nguyên văn · ${(taxonomyStats.clean_tags - (taxonomyStats.soft_tags || 0)).toLocaleString()} chủ thể / ${(taxonomyStats.soft_tags || 0).toLocaleString()} mềm`}
                      />
                    ) : (
                      <StudioBadge tone="amber" label="Chưa có file CSV" />
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <input
                      ref={csvInputRef}
                      type="file"
                      accept=".csv,text/csv"
                      onChange={handleUploadTaxonomyFile}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={uploadingCsv}
                      onClick={() => csvInputRef.current?.click()}
                      className="inline-flex h-7 items-center gap-1.5 rounded border border-[#383838] bg-[#262626] px-2.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                    >
                      <UploadSimple size={12} />
                      {uploadingCsv ? "Đang nạp…" : "Upload CSV mới"}
                    </button>
                  </div>
                </div>

                {taxonomyStats?.exists && (
                  <p className="text-[11px] text-[#8A8A8A]">
                    Giữ nguyên văn 100% ({taxonomyStats.clean_tags.toLocaleString()} / {taxonomyStats.total_rows.toLocaleString()} tag trang gốc, không chỉnh sửa hay xóa typo/biến thể). Khóa chéo chủ thể bằng Domain Gate + Whitelist Tag Mềm.
                  </p>
                )}

                {csvUploadNote && (
                  <p className="text-[11px] text-[#D4D4D4]">{csvUploadNote}</p>
                )}

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Auto-map tags</span>
                    <Switch
                      checked={form.tag_mapping_enabled ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_enabled: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Giữ Primary Tag đầu</span>
                    <Switch
                      checked={form.tag_mapping_keep_primary ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_keep_primary: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Hybrid AI rerank</span>
                    <Switch
                      checked={form.tag_mapping_ai_rerank ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_ai_rerank: v }))
                      }
                    />
                  </label>
                  <div className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-1.5 text-xs text-[#F5F5F5]">
                    <span>Max tags/ảnh</span>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={form.tag_mapping_max_tags ?? 5}
                      onChange={(e) =>
                        updateForm((f) => ({
                          ...f,
                          tag_mapping_max_tags: clampNum(
                            Number(e.target.value),
                            1,
                            10,
                            5
                          ),
                        }))
                      }
                      className="h-7 w-14 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* SECTION 2: Picassy Categories & Export Defaults */}
          <div className="grid grid-cols-1 gap-6 p-5 sm:p-6 lg:grid-cols-12">
            <div className="lg:col-span-4 space-y-1.5">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Picassy categories &amp; export defaults
              </h2>
              <p className="text-xs leading-relaxed text-[#A3A3A3]">
                Set your default save folder, image file format, filename convention, and the list of Picassy categories available when creating sets.
              </p>
            </div>

            <div className="lg:col-span-8 flex flex-col gap-4">
              <div className="flex flex-col gap-1">
                <label className="text-xs font-medium text-[#A3A3A3]">
                  Default export root folder
                </label>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={form.export_root_dir}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, export_root_dir: e.target.value }))
                    }
                    className="h-9 flex-1 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                  />
                  <StudioButton
                    variant="secondary"
                    onClick={async () => {
                      const chosen = await onPickExportFolder()
                      if (chosen) {
                        setForm((f) => ({ ...f, export_root_dir: chosen }))
                      }
                    }}
                    icon={<FolderOpen size={14} />}
                  >
                    Browse…
                  </StudioButton>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default image format
                  </label>
                  <Select
                    value={form.export_image_format}
                    onValueChange={(v) =>
                      v &&
                      setForm((f) => ({
                        ...f,
                        export_image_format:
                          v as StudioSettings["export_image_format"],
                      }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="original">
                        Original (preserve provenance)
                      </SelectItem>
                      <SelectItem value="png">PNG (.png)</SelectItem>
                      <SelectItem value="jpg">JPEG (.jpg)</SelectItem>
                      <SelectItem value="webp">WebP (.webp)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default aspect ratio
                  </label>
                  <Select
                    value={form.default_aspect_ratio}
                    onValueChange={(v) =>
                      v && setForm((f) => ({ ...f, default_aspect_ratio: v }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {aspectRatios.map((r) => (
                        <SelectItem key={r} value={r}>
                          {r}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default post-image export mode
                  </label>
                  <Select
                    value={form.default_metadata_export_mode || "csv"}
                    onValueChange={(v) =>
                      v &&
                      setForm((f) => ({
                        ...f,
                        default_metadata_export_mode:
                          v as StudioSettings["default_metadata_export_mode"],
                      }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="csv">Picassy CSV (pin-import.csv)</SelectItem>
                      <SelectItem value="none">Images only</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default CSV prompt column
                  </label>
                  <Select
                    value={form.default_include_prompt_policy || "auto_ai_prompts"}
                    onValueChange={(v) =>
                      v &&
                      setForm((f) => ({
                        ...f,
                        default_include_prompt_policy: v as IncludePromptPolicy,
                      }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="auto_ai_prompts">
                        Auto (ON cho AI Prompts, TẮT còn lại)
                      </SelectItem>
                      <SelectItem value="always_off">
                        Always OFF (7 cột — bỏ cột prompt)
                      </SelectItem>
                      <SelectItem value="always_on">
                        Always ON (8 cột — có cột prompt)
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default filename style
                  </label>
                  <Select
                    value={form.default_filename_style || "picassy_slug"}
                    onValueChange={(v) =>
                      v &&
                      updateForm((f) => ({
                        ...f,
                        default_filename_style: v as FilenameStyle,
                      }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="picassy_slug">
                        Picassy (keyword-1, 2…)
                      </SelectItem>
                      <SelectItem value="studio_seq">Legacy (001_slug)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>

              {/* Standalone Per-Category Prompt CSV Export Control (Task 3) */}
              <div className="rounded-md border border-[#383838] bg-[#171717] p-3.5 flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold text-[#FAFAFA]">
                      Xuất cột Prompt trong CSV (Tách riêng theo Category)
                    </p>
                    <p className="text-[11px] text-[#8A8A8A]">
                      Category được chọn sẽ mặc định xuất 8 cột (có prompt); các Category không chọn sẽ bỏ hẳn cột prompt (7 cột). Bạn vẫn có thể bật/tắt riêng trên từng bộ ảnh khi cần.
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={syncingPromptCsv}
                    onClick={handleSyncDiskPromptCsv}
                    className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-[#404040] bg-[#262626] px-3 text-xs font-medium text-[#FAFAFA] hover:border-[#737373] disabled:opacity-50 cursor-pointer"
                  >
                    <ArrowsClockwise
                      size={13}
                      className={syncingPromptCsv ? "animate-spin" : ""}
                    />
                    {syncingPromptCsv
                      ? "Đang đồng bộ CSV…"
                      : "Áp dụng & Sửa lại toàn bộ CSV trên đĩa"}
                  </button>
                </div>

                {form.default_include_prompt_policy === "auto_ai_prompts" ||
                !form.default_include_prompt_policy ? (
                  <div className="flex flex-wrap gap-1.5">
                    {(form.picassy_categories || DEFAULT_PICASSY_CATEGORIES).map(
                      (cat) => {
                        const enabled = (
                          form.prompt_csv_categories || ["AI Prompts"]
                        ).some((c) => c.toLowerCase() === cat.toLowerCase())
                        return (
                          <button
                            key={cat}
                            type="button"
                            onClick={() => handleTogglePromptCategory(cat)}
                            className={cn(
                              "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs transition-colors cursor-pointer",
                              enabled
                                ? "border-[#FAFAFA] bg-[#FAFAFA] text-[#121212] font-semibold"
                                : "border-[#2E2E2E] bg-[#1C1C1C] text-[#737373] hover:border-[#404040] hover:text-[#D4D4D4]"
                            )}
                          >
                            <span>{cat}</span>
                            <span className="font-mono-tech text-[10px]">
                              {enabled ? "ON (8-col)" : "OFF (7-col)"}
                            </span>
                          </button>
                        )
                      }
                    )}
                  </div>
                ) : (
                  <p className="text-[11px] text-[#A3A3A3]">
                    Đang khóa toàn cục ở chế độ{" "}
                    <strong className="text-[#FAFAFA]">
                      {form.default_include_prompt_policy === "always_off"
                        ? "Always OFF (7 cột — bỏ cột prompt cho mọi Category)"
                        : "Always ON (8 cột — có cột prompt cho mọi Category)"}
                    </strong>
                    . Chuyển &ldquo;Default CSV prompt column&rdquo; ở trên về Auto để bật/tắt theo từng Category.
                  </p>
                )}

                {syncPromptNote && (
                  <p className="text-[11px] text-[#D4D4D4]">{syncPromptNote}</p>
                )}
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Default set size
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={form.default_target_count}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        default_target_count:
                          e.target.value === ""
                            ? ("" as unknown as number)
                            : Number(e.target.value),
                      }))
                    }
                    onBlur={() =>
                      setForm((f) => ({
                        ...f,
                        default_target_count: Math.max(
                          1,
                          Math.round(Number(f.default_target_count) || 6)
                        ),
                      }))
                    }
                    className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 text-center font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Wave batch
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={form.default_batch_size}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        default_batch_size:
                          e.target.value === ""
                            ? ("" as unknown as number)
                            : Number(e.target.value),
                      }))
                    }
                    onBlur={() =>
                      setForm((f) => ({
                        ...f,
                        default_batch_size: Math.max(
                          1,
                          Math.round(Number(f.default_batch_size) || 4)
                        ),
                      }))
                    }
                    className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 text-center font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Session cap
                  </label>
                  <input
                    type="number"
                    min={2}
                    value={form.default_session_cap}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        default_session_cap:
                          e.target.value === ""
                            ? ("" as unknown as number)
                            : Number(e.target.value),
                      }))
                    }
                    onBlur={() =>
                      setForm((f) => ({
                        ...f,
                        default_session_cap: Math.max(
                          2,
                          Math.round(Number(f.default_session_cap) || 20)
                        ),
                      }))
                    }
                    className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 text-center font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>
              </div>

              {/* Picassy Categories Manager */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5 flex flex-col gap-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[#F5F5F5]">
                    Picassy categories (
                    {(form.picassy_categories || DEFAULT_PICASSY_CATEGORIES).length})
                  </span>
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={newCategoryInput}
                      onChange={(e) => setNewCategoryInput(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault()
                          handleAddCategory()
                        }
                      }}
                      placeholder="New category…"
                      className="h-7 w-40 rounded border border-[#2E2E2E] bg-[#262626] px-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#A3A3A3]"
                    />
                    <button
                      type="button"
                      onClick={handleAddCategory}
                      className="inline-flex h-7 items-center gap-1 rounded bg-[#FAFAFA] px-2.5 text-xs font-semibold text-[#121212] hover:bg-[#E5E5E5] cursor-pointer"
                    >
                      <Plus size={12} /> Add
                    </button>
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(form.picassy_categories || DEFAULT_PICASSY_CATEGORIES).map(
                    (cat) => (
                      <span
                        key={cat}
                        className="inline-flex items-center gap-1 rounded border border-[#2E2E2E] bg-[#262626] px-2.5 py-1 text-xs text-[#F5F5F5]"
                      >
                        {cat}
                        <button
                          type="button"
                          onClick={() => handleRemoveCategory(cat)}
                          title={`Remove ${cat}`}
                          className="rounded p-0.5 text-[#A3A3A3] hover:bg-[#EF4444]/15 hover:text-[#FCA5A5] cursor-pointer"
                        >
                          <X size={10} />
                        </button>
                      </span>
                    )
                  )}
                </div>
              </div>

              {/* CSV Tag Taxonomy Mapper (final_tag.csv) */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5 flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Tag size={14} className="text-[#F5F5F5]" />
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      100% Verbatim Sheet27 CSV Tag Mapper
                    </span>
                    {taxonomyStats?.exists ? (
                      <StudioBadge
                        tone="emerald"
                        label={`${taxonomyStats.clean_tags.toLocaleString()} / ${taxonomyStats.total_rows.toLocaleString()} nguyên văn · ${(taxonomyStats.clean_tags - (taxonomyStats.soft_tags || 0)).toLocaleString()} chủ thể / ${(taxonomyStats.soft_tags || 0).toLocaleString()} mềm`}
                      />
                    ) : (
                      <StudioBadge tone="amber" label="Chưa có file CSV" />
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <input
                      ref={csvInputRef}
                      type="file"
                      accept=".csv,text/csv"
                      onChange={handleUploadTaxonomyFile}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={uploadingCsv}
                      onClick={() => csvInputRef.current?.click()}
                      className="inline-flex h-7 items-center gap-1.5 rounded border border-[#383838] bg-[#262626] px-2.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                    >
                      <UploadSimple size={12} />
                      {uploadingCsv ? "Đang nạp…" : "Upload CSV mới"}
                    </button>
                  </div>
                </div>

                {taxonomyStats?.exists && (
                  <p className="text-[11px] text-[#8A8A8A]">
                    Giữ nguyên văn 100% ({taxonomyStats.clean_tags.toLocaleString()} / {taxonomyStats.total_rows.toLocaleString()} tag trang gốc, không chỉnh sửa hay xóa typo/biến thể). Khóa chéo chủ thể bằng Domain Gate + Whitelist Tag Mềm.
                  </p>
                )}

                {csvUploadNote && (
                  <p className="text-[11px] text-[#D4D4D4]">{csvUploadNote}</p>
                )}

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Auto-map tags</span>
                    <Switch
                      checked={form.tag_mapping_enabled ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_enabled: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Giữ Primary Tag đầu</span>
                    <Switch
                      checked={form.tag_mapping_keep_primary ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_keep_primary: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Hybrid AI rerank</span>
                    <Switch
                      checked={form.tag_mapping_ai_rerank ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_ai_rerank: v }))
                      }
                    />
                  </label>
                  <div className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-1.5 text-xs text-[#F5F5F5]">
                    <span>Max tags/ảnh</span>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={form.tag_mapping_max_tags ?? 5}
                      onChange={(e) =>
                        updateForm((f) => ({
                          ...f,
                          tag_mapping_max_tags: clampNum(
                            Number(e.target.value),
                            1,
                            10,
                            5
                          ),
                        }))
                      }
                      className="h-7 w-14 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* SECTION 3: Metadata AI Router & API Keys */}
          <div className="grid grid-cols-1 gap-6 p-5 sm:p-6 lg:grid-cols-12">
            <div className="lg:col-span-4 space-y-1.5">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Metadata AI router &amp; API keys
              </h2>
              <p className="text-xs leading-relaxed text-[#A3A3A3]">
                Offload post-image SEO writing (Option 1A) to a lightweight Vision/Text model or grammatical engine so Chrome CDP saves 100% of its quota for image rendering. Keys stay in local SQLite only.
              </p>
            </div>

            <div className="lg:col-span-8 flex flex-col gap-4">
              <div className="flex items-center justify-between rounded-md border border-[#2E2E2E] bg-[#171717] px-3.5 py-2.5">
                <div>
                  <p className="text-xs font-semibold text-[#F5F5F5]">
                    Enable AI Picassy metadata after each image
                  </p>
                  <p className="text-[11px] text-[#737373]">
                    Generates Title (&le;60), sentence-case Description (&le;160), and Alt text (100–125)
                  </p>
                </div>
                <Switch
                  checked={form.use_ai_caption_prompt ?? true}
                  onCheckedChange={(checked) =>
                    setForm((f) => ({ ...f, use_ai_caption_prompt: checked }))
                  }
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Metadata router
                  </label>
                  <Select
                    value={form.metadata_provider || "auto"}
                    onValueChange={(v) =>
                      v &&
                      setForm((f) => ({
                        ...f,
                        metadata_provider: v as MetadataProviderType,
                      }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="auto">Auto (API key → template)</SelectItem>
                      <SelectItem value="gemini">Google Gemini REST</SelectItem>
                      <SelectItem value="openai">OpenAI mini REST</SelectItem>
                      <SelectItem value="openai_compatible">
                        OpenAI-compatible (Ollama/OpenRouter)
                      </SelectItem>
                      <SelectItem value="template">
                        Instant grammatical (0 tokens)
                      </SelectItem>
                      <SelectItem value="browser_cdp">
                        Browser CDP turn #2
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Small model ID (Gemini 3.1 / OpenAI / Custom)
                  </label>
                  <input
                    type="text"
                    value={form.metadata_model || ""}
                    onChange={(e) =>
                      updateForm((f) => ({ ...f, metadata_model: e.target.value }))
                    }
                    placeholder="gemini-3.1-flash-lite-preview"
                    className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5]"
                  />
                  <div className="mt-1 flex flex-wrap gap-1">
                    {[
                      ["gemini-3.1-flash-lite-preview", "Gemini 3.1 Flash-Lite"],
                      ["gemini-3-flash-preview", "Gemini 3 Flash"],
                      ["gemini-2.5-flash-lite", "2.5 Flash-Lite"],
                      ["gpt-4o-mini", "GPT-4o mini"],
                    ].map(([mId, mShort]) => (
                      <button
                        key={mId}
                        type="button"
                        onClick={() =>
                          updateForm((f) => ({ ...f, metadata_model: mId }))
                        }
                        className={cn(
                          "rounded border px-1.5 py-0.5 font-mono-tech text-[10px] cursor-pointer",
                          form.metadata_model === mId
                            ? "border-[#FAFAFA] bg-[#262626] text-[#FAFAFA]"
                            : "border-[#2E2E2E] bg-[#171717] text-[#8A8A8A] hover:text-[#F5F5F5]"
                        )}
                      >
                        {mShort}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    Vision payload
                  </label>
                  <Select
                    value={form.metadata_vision_mode || "thumbnail_512"}
                    onValueChange={(v) =>
                      v &&
                      setForm((f) => ({
                        ...f,
                        metadata_vision_mode: v as MetadataVisionMode,
                      }))
                    }
                  >
                    <SelectTrigger className="h-9 text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="thumbnail_512">
                        512px JPEG thumbnail (~35KB)
                      </SelectItem>
                      <SelectItem value="text_only">
                        Text prompt only (0 image tokens)
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="flex flex-col gap-1">
                  <label className="text-xs font-medium text-[#A3A3A3]">
                    OpenAI-compatible base URL (optional)
                  </label>
                  <input
                    type="text"
                    value={form.metadata_api_base_url || ""}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        metadata_api_base_url: e.target.value,
                      }))
                    }
                    placeholder="https://openrouter.ai/api/v1"
                    className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>

                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-xs font-medium text-[#A3A3A3]">
                      Metadata API key pool (1 key/dòng — hỗ trợ xoay vòng Free Tier)
                    </label>
                    {settings?.metadata_api_key_configured && (
                      <span className="inline-flex items-center gap-1.5 text-[11px]">
                        <span className="text-[#FAFAFA]">✓ Đã lưu</span>
                        <button
                          type="button"
                          onClick={() => handleClearSecretKey("metadata_api_key")}
                          className="text-[#FCA5A5] hover:underline cursor-pointer"
                        >
                          Xóa
                        </button>
                      </span>
                    )}
                  </div>
                  <textarea
                    rows={2}
                    value={form.metadata_api_key || ""}
                    onChange={(e) =>
                      updateForm((f) => ({ ...f, metadata_api_key: e.target.value }))
                    }
                    placeholder={
                      settings?.metadata_api_key_configured
                        ? "Đã lưu key pool — dán key mới vào đây nếu muốn thay thế…"
                        : "Dán 1 hoặc nhiều AIzaSy… key từ Google AI Studio (mỗi dòng 1 key) hoặc để trống dùng key bên dưới…"
                    }
                    className="rounded-md border border-[#2E2E2E] bg-[#262626] p-2 font-mono-tech text-[11px] text-[#F5F5F5]"
                  />
                </div>
              </div>

              {/* Live 3-Row Anti-Repeat CSV Writer Test */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3 flex flex-col gap-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold text-[#F5F5F5]">
                      Kiểm tra viết CSV chống lặp câu ({form.metadata_model || "gemini-3.1-flash-lite-preview"})
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      Viết thử 3 dòng liên tiếp để kiểm tra kết nối API key và độ đa dạng cấu trúc câu Picassy
                    </p>
                  </div>
                  <StudioButton
                    variant="secondary"
                    loading={testingMeta}
                    onClick={handleTestMetadataWriter}
                  >
                    {testingMeta ? "Đang viết thử…" : "Test viết thử 3 dòng CSV"}
                  </StudioButton>
                </div>

                {metaTestError && (
                  <p className="text-xs text-[#FCA5A5]">{metaTestError}</p>
                )}

                {metaTestResult && (
                  <div className="space-y-2 rounded border border-[#262626] bg-[#121212] p-2.5 text-[11px]">
                    <div className="flex items-center justify-between text-[#A3A3A3]">
                      <span>Nguồn thực thi:</span>
                      <span className="font-mono-tech font-semibold text-[#FAFAFA]">
                        {metaTestResult.source_label}
                      </span>
                    </div>
                    <div className="divide-y divide-[#222222]">
                      {metaTestResult.samples.map((row) => (
                        <div key={row.index_num} className="py-1.5 first:pt-0 last:pb-0 space-y-0.5">
                          <p className="font-semibold text-[#F5F5F5]">
                            #{row.index_num} Title ({row.title.length}/60): {row.title}
                          </p>
                          <p className="text-[#D4D4D4]">
                            Desc ({row.description.length}/160): {row.description}
                          </p>
                          <p className="text-[#8A8A8A]">
                            Alt ({row.alt_text.length}/100–125): {row.alt_text}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              <div className="flex flex-col gap-1">
                <label className="text-xs font-medium text-[#A3A3A3]">
                  Default SEO caption prompt
                </label>
                <textarea
                  rows={2}
                  value={form.default_caption_prompt || ""}
                  onChange={(e) =>
                    setForm((f) => ({
                      ...f,
                      default_caption_prompt: e.target.value,
                    }))
                  }
                  className="w-full rounded-md border border-[#2E2E2E] bg-[#262626] p-2.5 text-xs text-[#F5F5F5]"
                />
              </div>

              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5 flex flex-col gap-3">
                <div className="flex items-center gap-2 text-xs text-[#A3A3A3]">
                  <ShieldCheck size={15} weight="fill" />
                  <span>
                    Stored locally in SQLite — never written to manifest.json, CSV, or logs.
                  </span>
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between">
                      <label className="flex items-center gap-1 text-xs font-medium text-[#A3A3A3]">
                        <Key size={12} /> Gemini / AI Studio key
                      </label>
                      {settings?.gemini_api_key_configured && (
                        <span className="inline-flex items-center gap-1 text-[10px]">
                          <span className="text-[#FAFAFA]">✓ Đã lưu</span>
                          <button
                            type="button"
                            onClick={() => handleClearSecretKey("gemini_api_key")}
                            className="text-[#FCA5A5] hover:underline cursor-pointer"
                          >
                            Xóa
                          </button>
                        </span>
                      )}
                    </div>
                    <input
                      type="password"
                      value={form.gemini_api_key}
                      onChange={(e) =>
                        updateForm((f) => ({ ...f, gemini_api_key: e.target.value }))
                      }
                      placeholder={
                        settings?.gemini_api_key_configured
                          ? "Đã lưu — dán key mới để thay…"
                          : "AIzaSy…"
                      }
                      className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>

                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between">
                      <label className="flex items-center gap-1 text-xs font-medium text-[#A3A3A3]">
                        <Key size={12} /> OpenAI key
                      </label>
                      {settings?.openai_api_key_configured && (
                        <span className="inline-flex items-center gap-1 text-[10px]">
                          <span className="text-[#FAFAFA]">✓ Đã lưu</span>
                          <button
                            type="button"
                            onClick={() => handleClearSecretKey("openai_api_key")}
                            className="text-[#FCA5A5] hover:underline cursor-pointer"
                          >
                            Xóa
                          </button>
                        </span>
                      )}
                    </div>
                    <input
                      type="password"
                      value={form.openai_api_key}
                      onChange={(e) =>
                        updateForm((f) => ({ ...f, openai_api_key: e.target.value }))
                      }
                      placeholder={
                        settings?.openai_api_key_configured
                          ? "Đã lưu — dán key mới để thay…"
                          : "sk-…"
                      }
                      className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>

                  <div className="flex flex-col gap-1">
                    <div className="flex items-center justify-between">
                      <label className="flex items-center gap-1 text-xs font-medium text-[#A3A3A3]">
                        <Key size={12} /> Pinterest v5 token
                      </label>
                      {settings?.pinterest_access_token_configured && (
                        <span className="inline-flex items-center gap-1 text-[10px]">
                          <span className="text-[#FAFAFA]">✓ Đã lưu</span>
                          <button
                            type="button"
                            onClick={() =>
                              handleClearSecretKey("pinterest_access_token")
                            }
                            className="text-[#FCA5A5] hover:underline cursor-pointer"
                          >
                            Xóa
                          </button>
                        </span>
                      )}
                    </div>
                    <input
                      type="password"
                      value={form.pinterest_access_token}
                      onChange={(e) =>
                        updateForm((f) => ({
                          ...f,
                          pinterest_access_token: e.target.value,
                        }))
                      }
                      placeholder={
                        settings?.pinterest_access_token_configured
                          ? "Đã lưu — dán token mới để thay…"
                          : "pina_…"
                      }
                      className="h-9 rounded-md border border-[#2E2E2E] bg-[#262626] px-3 font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>
                </div>
              </div>

              {/* CSV Tag Taxonomy Mapper (final_tag.csv) */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5 flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Tag size={14} className="text-[#F5F5F5]" />
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      100% Verbatim Sheet27 CSV Tag Mapper
                    </span>
                    {taxonomyStats?.exists ? (
                      <StudioBadge
                        tone="emerald"
                        label={`${taxonomyStats.clean_tags.toLocaleString()} / ${taxonomyStats.total_rows.toLocaleString()} nguyên văn · ${(taxonomyStats.clean_tags - (taxonomyStats.soft_tags || 0)).toLocaleString()} chủ thể / ${(taxonomyStats.soft_tags || 0).toLocaleString()} mềm`}
                      />
                    ) : (
                      <StudioBadge tone="amber" label="Chưa có file CSV" />
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <input
                      ref={csvInputRef}
                      type="file"
                      accept=".csv,text/csv"
                      onChange={handleUploadTaxonomyFile}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={uploadingCsv}
                      onClick={() => csvInputRef.current?.click()}
                      className="inline-flex h-7 items-center gap-1.5 rounded border border-[#383838] bg-[#262626] px-2.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                    >
                      <UploadSimple size={12} />
                      {uploadingCsv ? "Đang nạp…" : "Upload CSV mới"}
                    </button>
                  </div>
                </div>

                {taxonomyStats?.exists && (
                  <p className="text-[11px] text-[#8A8A8A]">
                    Giữ nguyên văn 100% ({taxonomyStats.clean_tags.toLocaleString()} / {taxonomyStats.total_rows.toLocaleString()} tag trang gốc, không chỉnh sửa hay xóa typo/biến thể). Khóa chéo chủ thể bằng Domain Gate + Whitelist Tag Mềm.
                  </p>
                )}

                {csvUploadNote && (
                  <p className="text-[11px] text-[#D4D4D4]">{csvUploadNote}</p>
                )}

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Auto-map tags</span>
                    <Switch
                      checked={form.tag_mapping_enabled ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_enabled: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Giữ Primary Tag đầu</span>
                    <Switch
                      checked={form.tag_mapping_keep_primary ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_keep_primary: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Hybrid AI rerank</span>
                    <Switch
                      checked={form.tag_mapping_ai_rerank ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_ai_rerank: v }))
                      }
                    />
                  </label>
                  <div className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-1.5 text-xs text-[#F5F5F5]">
                    <span>Max tags/ảnh</span>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={form.tag_mapping_max_tags ?? 5}
                      onChange={(e) =>
                        updateForm((f) => ({
                          ...f,
                          tag_mapping_max_tags: clampNum(
                            Number(e.target.value),
                            1,
                            10,
                            5
                          ),
                        }))
                      }
                      className="h-7 w-14 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* SECTION 4: Generation Guards & Workspace Maintenance */}
          <div className="grid grid-cols-1 gap-6 p-5 sm:p-6 lg:grid-cols-12">
            <div className="lg:col-span-4 space-y-1.5">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Generation guards &amp; workspace reset
              </h2>
              <p className="text-xs leading-relaxed text-[#A3A3A3]">
                Control automatic Gemini watermark removal, isolated chat threads per shot, similarity checks, browser tab recycling, and clean workspace resets.
              </p>
            </div>

            <div className="lg:col-span-8 flex flex-col gap-3">
              <div className="divide-y divide-[#2E2E2E] rounded-md border border-[#2E2E2E] bg-[#171717] px-3.5">
                <div className="flex items-center justify-between gap-4 py-3">
                  <div>
                    <p className="text-xs font-medium text-[#F5F5F5]">
                      Auto-remove Gemini watermark
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      Lossless reverse alpha blending + subpixel polish after each image
                    </p>
                  </div>
                  <Switch
                    checked={form.remove_watermark ?? true}
                    onCheckedChange={(checked) =>
                      setForm((f) => ({ ...f, remove_watermark: checked }))
                    }
                  />
                </div>

                <div className="py-3">
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <p className="text-xs font-medium text-[#F5F5F5]">
                        Natural sensor micro-grain &amp; anti-plastic tone finish
                      </p>
                      <p className="text-[11px] text-[#737373]">
                        Skin-aware YCbCr matte specular suppression, 2-scale organic film grain, filmic tone roll-off &amp; subtle lens optics on Real-World sets
                      </p>
                    </div>
                    <Switch
                      checked={form.natural_sensor_grain ?? true}
                      onCheckedChange={(checked) =>
                        setForm((f) => ({ ...f, natural_sensor_grain: checked }))
                      }
                    />
                  </div>
                  {(form.natural_sensor_grain ?? true) && (
                    <div className="mt-2.5 grid grid-cols-1 gap-2.5 rounded-md border border-[#2E2E2E] bg-[#171717] p-2.5 sm:grid-cols-2">
                      <label className="flex flex-col gap-1 text-[11px] text-[#A3A3A3]">
                        <span>Filter Preset</span>
                        <select
                          value={form.realism_finish_preset || "natural_matte"}
                          onChange={(e) =>
                            updateForm((f) => ({
                              ...f,
                              realism_finish_preset: e.target.value as RealismFinishPreset,
                            }))
                          }
                          className="h-8 rounded border border-[#2E2E2E] bg-[#222222] px-2 text-xs text-[#F5F5F5] outline-none focus:border-[#737373]"
                        >
                          <option value="natural_matte">Natural Matte (Khử bóng da cân bằng)</option>
                          <option value="editorial_matte_strong">Editorial Matte Strong (Trị bóng dầu mạnh)</option>
                          <option value="film_35mm_candid">Film 35mm Candid (Hạt phim rõ + Lifted Blacks)</option>
                          <option value="clean_studio">Clean Studio (Khử bóng nhẹ, nền trắng sạch)</option>
                          <option value="off">Off (Không áp filter)</option>
                        </select>
                      </label>
                      <label className="flex flex-col justify-between gap-1 text-[11px] text-[#A3A3A3]">
                        <span className="flex items-center justify-between">
                          <span>Strength</span>
                          <span className="font-mono-tech text-[#F5F5F5]">
                            {(form.realism_finish_strength ?? 1.0).toFixed(1)}x
                          </span>
                        </span>
                        <input
                          type="range"
                          min={0.4}
                          max={1.6}
                          step={0.1}
                          value={form.realism_finish_strength ?? 1.0}
                          onChange={(e) =>
                            updateForm((f) => ({
                              ...f,
                              realism_finish_strength: Number(e.target.value),
                            }))
                          }
                          className="h-2 w-full cursor-pointer accent-[#D4D4D4]"
                        />
                      </label>
                    </div>
                  )}
                </div>

                <div className="flex items-center justify-between gap-4 py-3">
                  <div>
                    <p className="text-xs font-medium text-[#F5F5F5]">
                      Open fresh chat per shot
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      Starts an isolated chat thread for each shot so prior frames cannot bias composition
                    </p>
                  </div>
                  <Switch
                    checked={form.fresh_chat_per_turn ?? true}
                    onCheckedChange={(checked) =>
                      setForm((f) => ({ ...f, fresh_chat_per_turn: checked }))
                    }
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-3">
                  <div>
                    <p className="text-xs font-medium text-[#F5F5F5]">
                      Reference similarity guard &amp; motif re-roll
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      Detects near-clones of reference inputs and retries with stronger motif redesign while keeping the reference attached
                    </p>
                  </div>
                  <Switch
                    checked={form.reference_similarity_check ?? true}
                    onCheckedChange={(checked) =>
                      setForm((f) => ({
                        ...f,
                        reference_similarity_check: checked,
                      }))
                    }
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-3">
                  <div>
                    <p className="text-xs font-medium text-[#F5F5F5]">
                      Drop reference image on final similarity retry
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      Off by default so retries preserve surface context
                    </p>
                  </div>
                  <Switch
                    checked={form.drop_ref_on_similarity_retry ?? false}
                    onCheckedChange={(checked) =>
                      setForm((f) => ({
                        ...f,
                        drop_ref_on_similarity_retry: checked,
                      }))
                    }
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-3">
                  <span className="text-xs text-[#F5F5F5]">
                    Max auto-retries per shot (network drop or clone rejection)
                  </span>
                  <input
                    type="number"
                    min={0}
                    max={4}
                    value={form.max_turn_retries ?? 2}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        max_turn_retries:
                          e.target.value === ""
                            ? ("" as unknown as number)
                            : Number(e.target.value),
                      }))
                    }
                    onBlur={() =>
                      setForm((f) => ({
                        ...f,
                        max_turn_retries: clampNum(f.max_turn_retries, 0, 4, 2),
                      }))
                    }
                    className="h-8 w-16 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-3">
                  <div>
                    <p className="text-xs font-medium text-[#F5F5F5]">
                      Recycle Chrome tab interval (shots)
                    </p>
                    <p className="text-[11px] text-[#737373]">
                      Opens a fresh browser tab every N shots to keep RAM flat on 100–1000 image sets
                    </p>
                  </div>
                  <input
                    type="number"
                    min={5}
                    max={100}
                    value={form.cdp_recycle_tab_interval ?? 20}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        cdp_recycle_tab_interval:
                          e.target.value === ""
                            ? ("" as unknown as number)
                            : Number(e.target.value),
                      }))
                    }
                    onBlur={() =>
                      setForm((f) => ({
                        ...f,
                        cdp_recycle_tab_interval: clampNum(
                          f.cdp_recycle_tab_interval,
                          5,
                          100,
                          20
                        ),
                      }))
                    }
                    className="h-8 w-16 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-3">
                  <span className="text-xs text-[#F5F5F5]">
                    dHash near-duplicate warning threshold (0–16 bits)
                  </span>
                  <input
                    type="number"
                    min={1}
                    max={16}
                    value={form.dhash_warning_threshold}
                    onChange={(e) =>
                      updateForm((f) => ({
                        ...f,
                        dhash_warning_threshold:
                          e.target.value === ""
                            ? ("" as unknown as number)
                            : Number(e.target.value),
                      }))
                    }
                    onBlur={() =>
                      setForm((f) => ({
                        ...f,
                        dhash_warning_threshold: clampNum(
                          f.dhash_warning_threshold,
                          1,
                          16,
                          6
                        ),
                      }))
                    }
                    className="h-8 w-16 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                  />
                </div>
              </div>

              {/* Workspace Reset Box */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-4 flex flex-col gap-2.5">
                <p className="text-xs font-semibold text-[#F5F5F5]">
                  Reset studio workspace history
                </p>
                <div className="flex items-center justify-between text-xs text-[#A3A3A3]">
                  <span>Also delete uploaded reference images</span>
                  <Switch checked={clearRefs} onCheckedChange={setClearRefs} />
                </div>
                <div className="flex items-center justify-between text-xs text-[#A3A3A3]">
                  <span>Also delete exported folders inside ./exports/</span>
                  <Switch
                    checked={deleteExports}
                    onCheckedChange={setDeleteExports}
                  />
                </div>
                <div className="pt-1">
                  <StudioButton
                    variant="danger"
                    loading={resetting}
                    onClick={handleReset}
                    icon={<Trash size={14} />}
                  >
                    Reset studio workspace
                  </StudioButton>
                </div>
              </div>

              {/* CSV Tag Taxonomy Mapper (final_tag.csv) */}
              <div className="rounded-md border border-[#2E2E2E] bg-[#171717] p-3.5 flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Tag size={14} className="text-[#F5F5F5]" />
                    <span className="text-xs font-semibold text-[#F5F5F5]">
                      100% Verbatim Sheet27 CSV Tag Mapper
                    </span>
                    {taxonomyStats?.exists ? (
                      <StudioBadge
                        tone="emerald"
                        label={`${taxonomyStats.clean_tags.toLocaleString()} / ${taxonomyStats.total_rows.toLocaleString()} nguyên văn · ${(taxonomyStats.clean_tags - (taxonomyStats.soft_tags || 0)).toLocaleString()} chủ thể / ${(taxonomyStats.soft_tags || 0).toLocaleString()} mềm`}
                      />
                    ) : (
                      <StudioBadge tone="amber" label="Chưa có file CSV" />
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <input
                      ref={csvInputRef}
                      type="file"
                      accept=".csv,text/csv"
                      onChange={handleUploadTaxonomyFile}
                      className="hidden"
                    />
                    <button
                      type="button"
                      disabled={uploadingCsv}
                      onClick={() => csvInputRef.current?.click()}
                      className="inline-flex h-7 items-center gap-1.5 rounded border border-[#383838] bg-[#262626] px-2.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
                    >
                      <UploadSimple size={12} />
                      {uploadingCsv ? "Đang nạp…" : "Upload CSV mới"}
                    </button>
                  </div>
                </div>

                {taxonomyStats?.exists && (
                  <p className="text-[11px] text-[#8A8A8A]">
                    Giữ nguyên văn 100% ({taxonomyStats.clean_tags.toLocaleString()} / {taxonomyStats.total_rows.toLocaleString()} tag trang gốc, không chỉnh sửa hay xóa typo/biến thể). Khóa chéo chủ thể bằng Domain Gate + Whitelist Tag Mềm.
                  </p>
                )}

                {csvUploadNote && (
                  <p className="text-[11px] text-[#D4D4D4]">{csvUploadNote}</p>
                )}

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Auto-map tags</span>
                    <Switch
                      checked={form.tag_mapping_enabled ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_enabled: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Giữ Primary Tag đầu</span>
                    <Switch
                      checked={form.tag_mapping_keep_primary ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_keep_primary: v }))
                      }
                    />
                  </label>
                  <label className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-2 text-xs text-[#F5F5F5]">
                    <span>Hybrid AI rerank</span>
                    <Switch
                      checked={form.tag_mapping_ai_rerank ?? true}
                      onCheckedChange={(v) =>
                        updateForm((f) => ({ ...f, tag_mapping_ai_rerank: v }))
                      }
                    />
                  </label>
                  <div className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#1C1C1C] px-2.5 py-1.5 text-xs text-[#F5F5F5]">
                    <span>Max tags/ảnh</span>
                    <input
                      type="number"
                      min={1}
                      max={10}
                      value={form.tag_mapping_max_tags ?? 5}
                      onChange={(e) =>
                        updateForm((f) => ({
                          ...f,
                          tag_mapping_max_tags: clampNum(
                            Number(e.target.value),
                            1,
                            10,
                            5
                          ),
                        }))
                      }
                      className="h-7 w-14 rounded border border-[#2E2E2E] bg-[#262626] text-center font-mono-tech text-xs text-[#F5F5F5]"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </StudioPanel>

      {/* Bottom Save Button */}
      <div className="flex justify-end">
        <StudioButton
          variant="primary"
          loading={saving}
          onClick={handleSave}
          icon={<FloppyDisk size={15} />}
        >
          {saving ? "Saving…" : "Save settings"}
        </StudioButton>
      </div>
    </div>
  )
}
