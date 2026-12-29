import * as React from "react"
import {
  Lightning,
  Pause,
  Play,
  UploadSimple,
  CheckSquare,
  Square,
  MagnifyingGlass,
} from "@phosphor-icons/react"
import { StudioBadge, StudioButton } from "@/components/shared/StudioPrimitives"
import { Switch } from "@/components/ui/switch"
import {
  bulkQueueYoloJobs,
  parseYoloTagCsv,
  pauseAllJobs,
  pauseJob,
  resumeAllJobs,
  resumeJob,
  retryFailedTurns,
  type BulkQueueJobsResponse,
  type CdpSlotStatus,
  type ExportImageFormat,
  type ImageSetJob,
  type ParsedTagCsvColumn,
  type PinterestCdpStatus,
  type ProviderModel,
  type StudioTab,
} from "@/services/studioApi"
import { cn } from "@/lib/utils"

function isYoloAutoJob(j: ImageSetJob): boolean {
  return (
    j.reference_mode === "ref_to_prompt" &&
    Boolean(j.reverse_prompt_config?.auto_discover_refs)
  )
}

export interface YoloBatchScreenProps {
  providers: ProviderModel[]
  picassyCategories: string[]
  cdpSlots: CdpSlotStatus[]
  pinterestCdp: PinterestCdpStatus | null
  jobs: ImageSetJob[]
  onSelectJob?: (job: ImageSetJob, tab?: StudioTab) => void
  onQueueCompleted: (res: BulkQueueJobsResponse) => Promise<void>
  onQueueStateChanged: (
    message: string,
    tone?: "emerald" | "amber" | "rose" | "sky" | "neutral"
  ) => Promise<void>
}

const RATIO_KEYS = ["9:16", "2:3", "4:5", "1:1", "3:2", "16:9"] as const
type RatioKey = (typeof RATIO_KEYS)[number]

const RATIO_PRESETS: Array<{
  id: string
  label: string
  weights: Record<RatioKey, number>
}> = [
  {
    id: "vertical_916_mix",
    label: "9:16 Chủ đạo (50/25/15/10)",
    weights: { "9:16": 50, "2:3": 25, "4:5": 15, "1:1": 10, "3:2": 0, "16:9": 0 },
  },
  {
    id: "wide_multi",
    label: "Đa tỷ lệ rộng (40/25/15/10/10)",
    weights: { "9:16": 40, "2:3": 25, "4:5": 15, "1:1": 10, "3:2": 10, "16:9": 0 },
  },
  {
    id: "vertical_only",
    label: "Thuần dọc (60/25/15)",
    weights: { "9:16": 60, "2:3": 25, "4:5": 15, "1:1": 0, "3:2": 0, "16:9": 0 },
  },
  {
    id: "only_916",
    label: "Chỉ 9:16 (100%)",
    weights: { "9:16": 100, "2:3": 0, "4:5": 0, "1:1": 0, "3:2": 0, "16:9": 0 },
  },
]

const DEFAULT_WEIGHTS: Record<RatioKey, number> = {
  "9:16": 50,
  "2:3": 25,
  "4:5": 15,
  "1:1": 10,
  "3:2": 0,
  "16:9": 0,
}

export function YoloBatchScreen({
  providers,
  picassyCategories,
  cdpSlots,
  pinterestCdp,
  jobs,
  onSelectJob,
  onQueueCompleted,
  onQueueStateChanged,
}: YoloBatchScreenProps) {
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)

  const [sourceName, setSourceName] = React.useState("")
  const [columns, setColumns] = React.useState<ParsedTagCsvColumn[]>([])
  const [selectedColIdx, setSelectedColIdx] = React.useState(0)
  const [rawPaste, setRawPaste] = React.useState("")
  const [inputMode, setInputMode] = React.useState<"csv" | "paste">("csv")
  const [existingServerKeys, setExistingServerKeys] = React.useState<Set<string>>(
    () => new Set()
  )
  const [search, setSearch] = React.useState("")
  const [selectedTags, setSelectedTags] = React.useState<Set<string>>(() => new Set())
  const [skipExisting, setSkipExisting] = React.useState(true)
  const [maxJobs, setMaxJobs] = React.useState<number>(0)

  // YOLO defaults matching user specs
  const [category, setCategory] = React.useState("Models")
  const [customCategory, setCustomCategory] = React.useState("")
  const [model, setModel] = React.useState("chrome-cdp/muse")
  const [targetCount, setTargetCount] = React.useState<number>(40)
  const [imageFormat, setImageFormat] = React.useState<ExportImageFormat>("jpg")
  const [onlyPrimaryTag, setOnlyPrimaryTag] = React.useState(true)
  const [multiRatioEnabled, setMultiRatioEnabled] = React.useState(true)
  const [ratioWeights, setRatioWeights] =
    React.useState<Record<RatioKey, number>>(DEFAULT_WEIGHTS)
  const [reversePreset, setReversePreset] = React.useState("editorial_vibe_lock")
  const [matchRefOrientation, setMatchRefOrientation] = React.useState(true)
  const [mixVariationAxes, setMixVariationAxes] = React.useState(false)

  const [parsing, setParsing] = React.useState(false)
  const [submitting, setSubmitting] = React.useState(false)
  const [queueBusy, setQueueBusy] = React.useState(false)
  const [localError, setLocalError] = React.useState<string | null>(null)

  const [rowBusyId, setRowBusyId] = React.useState<number | null>(null)

  const tagJobMap = React.useMemo(() => {
    const m = new Map<string, ImageSetJob>()
    for (const j of jobs) {
      if (
        j.status !== "completed" &&
        j.status !== "completed_with_errors" &&
        j.status !== "running" &&
        j.status !== "paused"
      ) {
        continue
      }
      const keys = [
        j.theme?.trim().toLowerCase(),
        j.primary_tag?.trim().toLowerCase(),
      ].filter(Boolean) as string[]
      for (const k of keys) {
        const prev = m.get(k)
        // Prefer running/paused status or newer job
        if (!prev || j.id > prev.id) m.set(k, j)
      }
    }
    return m
  }, [jobs])

  const existingKeys = React.useMemo(() => {
    const out = new Set<string>(existingServerKeys)
    for (const k of tagJobMap.keys()) out.add(k)
    return out
  }, [existingServerKeys, tagJobMap])

  const allCategoryOptions = React.useMemo(() => {
    const out: string[] = []
    const push = (val: string) => {
      const clean = val.trim()
      if (clean && !out.some((x) => x.toLowerCase() === clean.toLowerCase())) {
        out.push(clean)
      }
    }
    push("Models")
    for (const c of picassyCategories) push(c)
    return out
  }, [picassyCategories])

  const activeTags = React.useMemo(() => {
    if (inputMode === "paste") {
      const seen = new Set<string>()
      const vals: string[] = []
      for (const line of rawPaste.split(/\r?\n/)) {
        const clean = line.replace(/\s+/g, " ").trim()
        if (clean && !seen.has(clean.toLowerCase())) {
          seen.add(clean.toLowerCase())
          vals.push(clean)
        }
      }
      return vals
    }
    return columns[selectedColIdx]?.tags || []
  }, [inputMode, rawPaste, columns, selectedColIdx])

  // Auto-select new tags when CSV column or paste changes
  React.useEffect(() => {
    const next = new Set<string>()
    for (const t of activeTags) {
      if (!skipExisting || !existingKeys.has(t.toLowerCase())) {
        next.add(t)
      }
    }
    setSelectedTags(next)
  }, [activeTags, skipExisting]) // eslint-disable-line react-hooks/exhaustive-deps

  const filteredTags = React.useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return activeTags
    return activeTags.filter((t) => t.toLowerCase().includes(q))
  }, [activeTags, search])

  const selectedList = React.useMemo(() => {
    const ordered = activeTags.filter((t) => selectedTags.has(t))
    return maxJobs > 0 ? ordered.slice(0, maxJobs) : ordered
  }, [activeTags, selectedTags, maxJobs])

  const yoloQueueJobs = React.useMemo(
    () =>
      jobs
        .filter((j) => isYoloAutoJob(j) && (j.status === "running" || j.status === "paused"))
        .sort((a, b) => a.id - b.id),
    [jobs]
  )
  const yoloRunningCount = yoloQueueJobs.filter((j) => j.status === "running").length
  const yoloPausedJobs = yoloQueueJobs.filter((j) => j.status === "paused")
  const yoloPausedCount = yoloPausedJobs.length
  const runningCount = jobs.filter((j) => j.status === "running").length
  const onlineMuseSlots = cdpSlots.filter((s) => s.enabled && s.connected)
  const effectiveSlots = Math.max(1, onlineMuseSlots.length)
  const totalShots = selectedList.length * Math.max(1, targetCount)
  // Rough live estimate: ~40s/shot single slot, ~20s/shot dual slot
  const estHours = (totalShots * (40 / effectiveSlots)) / 3600

  const handleFilePicked = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ""
    if (!file) return
    setParsing(true)
    setLocalError(null)
    try {
      const res = await parseYoloTagCsv(file)
      setSourceName(res.filename)
      setColumns(res.columns || [])
      setSelectedColIdx(0)
      setExistingServerKeys(new Set(res.existing_tags_lower || []))
      setInputMode("csv")
      if (!res.columns || res.columns.length === 0) {
        setLocalError("Không tìm thấy tag hợp lệ trong file CSV này.")
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Không thể đọc file CSV.")
    } finally {
      setParsing(false)
    }
  }

  const toggleTag = (tag: string) => {
    setSelectedTags((prev) => {
      const next = new Set(prev)
      if (next.has(tag)) next.delete(tag)
      else next.add(tag)
      return next
    })
  }

  const selectAllNew = () => {
    const next = new Set<string>()
    for (const t of activeTags) {
      if (!existingKeys.has(t.toLowerCase())) next.add(t)
    }
    setSelectedTags(next)
  }

  const selectAll = () => {
    setSelectedTags(new Set(activeTags))
  }

  const clearSelection = () => {
    setSelectedTags(new Set())
  }

  const activeWeightsPayload = React.useMemo(() => {
    if (!multiRatioEnabled) return null
    const clean: Record<string, number> = {}
    let sum = 0
    for (const k of RATIO_KEYS) {
      const v = Math.max(0, Math.round(Number(ratioWeights[k]) || 0))
      if (v > 0) {
        clean[k] = v
        sum += v
      }
    }
    return sum > 0 ? clean : null
  }, [multiRatioEnabled, ratioWeights])

  const handleSubmit = async (autoStart: boolean) => {
    if (selectedList.length === 0) {
      setLocalError("Chọn ít nhất 1 tag để tạo hàng đợi.")
      return
    }
    const effCategory =
      category === "__custom__" ? customCategory.trim() || "Models" : category
    setSubmitting(true)
    setLocalError(null)
    try {
      const res = await bulkQueueYoloJobs({
        tags: selectedList,
        category: effCategory,
        target_count: Math.max(1, Math.round(Number(targetCount) || 40)),
        model,
        aspect_ratio: "9:16",
        aspect_ratio_weights: activeWeightsPayload,
        export_image_format: imageFormat,
        auto_map_tags: !onlyPrimaryTag,
        metadata_language: "English",
        metadata_export_mode: "csv",
        realism_mode: "real_world",
        preferred_cdp_slot: 0,
        reverse_prompt_config: {
          preset: reversePreset,
          match_ref_orientation: matchRefOrientation,
          mix_variation_axes: mixVariationAxes,
          unique_ref_per_shot: true,
          auto_discover_refs: true,
          auto_discover_limit: 0,
          auto_discover_curate: true,
        },
        skip_existing: skipExisting,
        max_jobs: maxJobs > 0 ? maxJobs : 0,
        auto_start: autoStart,
      })
      await onQueueCompleted(res)
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Tạo hàng đợi YOLO thất bại.")
    } finally {
      setSubmitting(false)
    }
  }

  const handlePauseAll = async () => {
    setQueueBusy(true)
    try {
      const res = await pauseAllJobs()
      await onQueueStateChanged(
        `Đã tạm dừng ${res.paused_count} job đang chạy/chờ.`,
        "amber"
      )
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Pause All thất bại.")
    } finally {
      setQueueBusy(false)
    }
  }

  const handleResumeYolo = async () => {
    if (yoloPausedJobs.length === 0) return
    setQueueBusy(true)
    try {
      const targetIds = yoloPausedJobs.map((j) => j.id)
      const res = await resumeAllJobs({ jobIds: targetIds, onlyYoloAuto: true })
      await onQueueStateChanged(
        `Đã đưa ${res.resumed_count} job YOLO trở lại hàng đợi (không động đến job cũ khác).`,
        "emerald"
      )
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Resume YOLO Queue thất bại.")
    } finally {
      setQueueBusy(false)
    }
  }

  const handleRowAction = async (
    jobId: number,
    action: "pause" | "resume" | "retry"
  ) => {
    setRowBusyId(jobId)
    setLocalError(null)
    try {
      if (action === "pause") {
        await pauseJob(jobId)
        await onQueueStateChanged(`Đã tạm dừng Job #${jobId}.`, "amber")
      } else if (action === "resume") {
        await resumeJob(jobId)
        await onQueueStateChanged(`Đã chạy tiếp Job #${jobId}.`, "emerald")
      } else {
        await retryFailedTurns(jobId)
        await onQueueStateChanged(`Đã xếp lại các shot lỗi của Job #${jobId}.`, "sky")
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Không thể cập nhật job.")
    } finally {
      setRowBusyId(null)
    }
  }

  const totalPct = RATIO_KEYS.reduce(
    (acc, k) => acc + Math.max(0, Number(ratioWeights[k]) || 0),
    0
  )

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 p-4 md:p-6">
      {/* Header & Live Queue Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#2A2A2A] bg-[#161616] px-4 py-3.5">
        <div className="space-y-0.5">
          <div className="flex items-center gap-2">
            <Lightning size={18} className="text-[#E5E5E5]" />
            <h1 className="text-base font-semibold text-[#FAFAFA]">
              YOLO Batch Queue
            </h1>
            <StudioBadge tone="emerald" label="Full-Auto Ref 1:1" />
          </div>
          <p className="text-xs text-[#8A8A8A]">
            Nạp file CSV tùy chỉnh để chạy tự động hàng loạt tag qua các Slot Muse đang bật.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StudioBadge
            tone={onlineMuseSlots.length > 0 ? "emerald" : "amber"}
            label={`Muse: ${onlineMuseSlots.length} slot online`}
          />
          <StudioBadge
            tone={pinterestCdp?.connected ? "emerald" : "neutral"}
            label={pinterestCdp?.connected ? "Pin :9226 Online" : "Pin :9226 Standby"}
          />
          <StudioBadge tone="sky" label={`YOLO Running: ${yoloRunningCount}`} />
          <StudioBadge tone="neutral" label={`YOLO Paused: ${yoloPausedCount}`} />
          <StudioButton
            variant="secondary"
            loading={queueBusy}
            disabled={runningCount === 0}
            onClick={handlePauseAll}
            icon={<Pause size={13} />}
            className="h-8 px-2.5 text-xs"
          >
            Pause All
          </StudioButton>
          <StudioButton
            variant="secondary"
            loading={queueBusy}
            disabled={yoloPausedCount === 0}
            onClick={handleResumeYolo}
            icon={<Play size={13} />}
            className="h-8 px-2.5 text-xs"
          >
            Resume YOLO ({yoloPausedCount})
          </StudioButton>
        </div>
      </div>

      {localError && (
        <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200">
          {localError}
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left: CSV / Tag List */}
        <section className="flex flex-col gap-3 rounded-lg border border-[#2A2A2A] bg-[#161616] p-4 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-[#F5F5F5]">
              1. Nguồn CSV &amp; Danh sách Tag
            </h2>
            <div className="inline-flex overflow-hidden rounded border border-[#2E2E2E] bg-[#1C1C1C] text-[11px]">
              <button
                type="button"
                onClick={() => setInputMode("csv")}
                className={cn(
                  "px-2.5 py-1 cursor-pointer",
                  inputMode === "csv"
                    ? "bg-[#303030] text-[#FAFAFA]"
                    : "text-[#8A8A8A] hover:text-[#D4D4D4]"
                )}
              >
                Upload CSV
              </button>
              <button
                type="button"
                onClick={() => setInputMode("paste")}
                className={cn(
                  "px-2.5 py-1 cursor-pointer",
                  inputMode === "paste"
                    ? "bg-[#303030] text-[#FAFAFA]"
                    : "text-[#8A8A8A] hover:text-[#D4D4D4]"
                )}
              >
                Dán danh sách
              </button>
            </div>
          </div>

          {inputMode === "csv" ? (
            <div className="flex flex-col gap-2">
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,.txt"
                onChange={handleFilePicked}
                className="hidden"
              />
              <button
                type="button"
                disabled={parsing}
                onClick={() => fileInputRef.current?.click()}
                className="flex items-center justify-center gap-2 rounded-md border border-dashed border-[#3F3F3F] bg-[#1C1C1C] px-4 py-5 text-xs text-[#D4D4D4] transition hover:border-[#737373] hover:bg-[#222222] cursor-pointer"
              >
                <UploadSimple size={16} />
                {parsing
                  ? "Đang đọc file CSV..."
                  : sourceName
                    ? `Đã nạp: ${sourceName} (${activeTags.length} tag) — bấm để đổi file`
                    : "Chọn file CSV / TXT (vd: merged_tags_split.csv)"}
              </button>
              {columns.length > 1 && (
                <label className="flex items-center justify-between gap-2 text-xs text-[#A3A3A3]">
                  <span>Chọn cột tag:</span>
                  <select
                    value={selectedColIdx}
                    onChange={(e) => setSelectedColIdx(Number(e.target.value))}
                    className="h-8 rounded border border-[#2E2E2E] bg-[#222222] px-2 text-xs text-[#F5F5F5]"
                  >
                    {columns.map((c, idx) => (
                      <option key={`${c.name}-${idx}`} value={idx}>
                        {c.name} ({c.tags.length} tag)
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
          ) : (
            <textarea
              value={rawPaste}
              onChange={(e) => setRawPaste(e.target.value)}
              rows={5}
              placeholder={"Mỗi dòng 1 tag chính...\n90s Supermodel\nActor Headshots\nAsian Male Model"}
              className="w-full rounded-md border border-[#2E2E2E] bg-[#1C1C1C] p-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#737373]"
            />
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 border-y border-[#262626] py-2.5">
            <label className="flex items-center gap-2 text-xs text-[#D4D4D4]">
              <Switch
                checked={skipExisting}
                onCheckedChange={(v) => setSkipExisting(v)}
              />
              <span>Bỏ qua tag đã chạy trong DB</span>
            </label>
            <div className="flex items-center gap-1.5 text-[11px] text-[#A3A3A3]">
              <span>Giới hạn đợt:</span>
              {[10, 20, 40, 0].map((val) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setMaxJobs(val)}
                  className={cn(
                    "rounded border px-2 py-0.5 cursor-pointer",
                    maxJobs === val
                      ? "border-[#737373] bg-[#303030] text-[#FAFAFA]"
                      : "border-[#2E2E2E] bg-[#1C1C1C] text-[#8A8A8A] hover:text-[#D4D4D4]"
                  )}
                >
                  {val === 0 ? "Tất cả" : val}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="relative flex-1 min-w-[160px]">
              <MagnifyingGlass
                size={13}
                className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[#737373]"
              />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Lọc tag..."
                className="h-8 w-full rounded border border-[#2E2E2E] bg-[#1C1C1C] pl-8 pr-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#737373]"
              />
            </div>
            <div className="flex items-center gap-1.5 text-[11px]">
              <button
                type="button"
                onClick={selectAllNew}
                className="rounded border border-[#2E2E2E] bg-[#222222] px-2 py-1 text-[#D4D4D4] hover:border-[#525252] cursor-pointer"
              >
                Chọn mới
              </button>
              <button
                type="button"
                onClick={selectAll}
                className="rounded border border-[#2E2E2E] bg-[#222222] px-2 py-1 text-[#D4D4D4] hover:border-[#525252] cursor-pointer"
              >
                Tất cả
              </button>
              <button
                type="button"
                onClick={clearSelection}
                className="rounded border border-[#2E2E2E] bg-[#222222] px-2 py-1 text-[#8A8A8A] hover:text-[#F5F5F5] cursor-pointer"
              >
                Bỏ chọn
              </button>
            </div>
          </div>

          <div className="flex max-h-[340px] flex-col divide-y divide-[#222222] overflow-y-auto rounded-md border border-[#262626] bg-[#121212]">
            {filteredTags.length === 0 ? (
              <div className="p-6 text-center text-xs text-[#737373]">
                Chưa có tag nào — tải lên file CSV hoặc dán danh sách ở trên.
              </div>
            ) : (
              filteredTags.map((tag) => {
                const matchedJob = tagJobMap.get(tag.toLowerCase())
                const exists = existingKeys.has(tag.toLowerCase())
                const checked = selectedTags.has(tag)
                const isPartial =
                  matchedJob &&
                  (matchedJob.status === "running" || matchedJob.status === "paused")
                const badgeTone = isPartial
                  ? matchedJob.status === "running"
                    ? "sky"
                    : "amber"
                  : exists
                    ? "neutral"
                    : "emerald"
                const badgeLabel = isPartial
                  ? `Đang dở ${matchedJob.counts?.completed ?? 0}/${matchedJob.counts?.total ?? matchedJob.target_count}`
                  : exists
                    ? "Đã xong"
                    : "Mới"
                return (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => toggleTag(tag)}
                    className="flex items-center justify-between gap-2 px-3 py-2 text-left text-xs hover:bg-[#1C1C1C] cursor-pointer"
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      {checked ? (
                        <CheckSquare size={14} className="shrink-0 text-emerald-400" />
                      ) : (
                        <Square size={14} className="shrink-0 text-[#525252]" />
                      )}
                      <span
                        className={cn(
                          "truncate",
                          checked ? "text-[#FAFAFA]" : "text-[#8A8A8A]"
                        )}
                      >
                        {tag}
                      </span>
                    </span>
                    <StudioBadge tone={badgeTone} label={badgeLabel} />
                  </button>
                )
              })
            )}
          </div>
          <p className="text-[11px] text-[#737373]">
            Đang chọn <strong className="text-[#F5F5F5]">{selectedList.length}</strong> /{" "}
            {activeTags.length} tag
            {maxJobs > 0 && selectedTags.size > maxJobs
              ? ` (giới hạn ${maxJobs} job/đợt)`
              : ""}
            .
          </p>
        </section>

        {/* Right: YOLO Config */}
        <section className="flex flex-col gap-4 rounded-lg border border-[#2A2A2A] bg-[#161616] p-4 lg:col-span-6">
          <h2 className="text-sm font-semibold text-[#F5F5F5]">
            2. Cấu hình YOLO (Mặc định sẵn)
          </h2>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-[#A3A3A3]">
              <span>Category</span>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="h-9 rounded border border-[#2E2E2E] bg-[#222222] px-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#737373]"
              >
                {allCategoryOptions.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
                <option value="__custom__">+ Tự nhập Category...</option>
              </select>
              {category === "__custom__" && (
                <input
                  type="text"
                  value={customCategory}
                  onChange={(e) => setCustomCategory(e.target.value)}
                  placeholder="Tên category..."
                  className="mt-1 h-8 rounded border border-[#2E2E2E] bg-[#1C1C1C] px-2 text-xs text-[#F5F5F5]"
                />
              )}
            </label>

            <label className="flex flex-col gap-1 text-xs text-[#A3A3A3]">
              <span>Model AI</span>
              <select
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="h-9 rounded border border-[#2E2E2E] bg-[#222222] px-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#737373]"
              >
                {providers.length > 0 ? (
                  providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))
                ) : (
                  <option value="chrome-cdp/muse">Muse (Chrome CDP)</option>
                )}
              </select>
            </label>

            <label className="flex flex-col gap-1 text-xs text-[#A3A3A3]">
              <span>Số ảnh mỗi tag</span>
              <div className="flex items-center gap-1.5">
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={targetCount}
                  onChange={(e) =>
                    setTargetCount(Math.max(1, Math.min(500, Number(e.target.value) || 40)))
                  }
                  className="h-9 w-20 rounded border border-[#2E2E2E] bg-[#222222] px-2 text-center font-mono-tech text-xs text-[#F5F5F5]"
                />
                {[20, 30, 40, 50].map((n) => (
                  <button
                    key={n}
                    type="button"
                    onClick={() => setTargetCount(n)}
                    className={cn(
                      "h-9 flex-1 rounded border text-[11px] cursor-pointer",
                      targetCount === n
                        ? "border-[#737373] bg-[#303030] text-[#FAFAFA]"
                        : "border-[#2E2E2E] bg-[#1C1C1C] text-[#8A8A8A]"
                    )}
                  >
                    {n}
                  </button>
                ))}
              </div>
            </label>

            <label className="flex flex-col gap-1 text-xs text-[#A3A3A3]">
              <span>Định dạng ảnh xuất</span>
              <select
                value={imageFormat}
                onChange={(e) => setImageFormat(e.target.value as ExportImageFormat)}
                className="h-9 rounded border border-[#2E2E2E] bg-[#222222] px-2.5 text-xs text-[#F5F5F5] outline-none focus:border-[#737373]"
              >
                <option value="jpg">JPEG (.jpg)</option>
                <option value="webp">WebP (.webp)</option>
                <option value="png">PNG (.png)</option>
                <option value="original">Original</option>
              </select>
            </label>
          </div>

          <label className="flex items-center justify-between gap-3 rounded-md border border-[#2A2A2A] bg-[#1C1C1C] px-3 py-2.5">
            <div>
              <div className="text-xs font-medium text-[#F5F5F5]">
                Chỉ xuất 1 tag chính duy nhất
              </div>
              <div className="text-[11px] text-[#737373]">
                Tắt tự động map tag từ CSV (`auto_map_tags = false`).
              </div>
            </div>
            <Switch
              checked={onlyPrimaryTag}
              onCheckedChange={(v) => setOnlyPrimaryTag(v)}
            />
          </label>

          {/* Multi-ratio variation */}
          <div className="flex flex-col gap-2.5 rounded-md border border-[#2A2A2A] bg-[#1C1C1C] p-3">
            <div className="flex items-center justify-between gap-2">
              <div>
                <div className="text-xs font-medium text-[#F5F5F5]">
                  Biến thiên nhiều tỷ lệ (9:16 chủ đạo)
                </div>
                <div className="text-[11px] text-[#737373]">
                  Tổng trọng số hiện tại: {multiRatioEnabled ? `${totalPct}%` : "Chỉ 9:16"}
                </div>
              </div>
              <Switch
                checked={multiRatioEnabled}
                onCheckedChange={(v) => setMultiRatioEnabled(v)}
              />
            </div>

            {multiRatioEnabled && (
              <>
                <div className="flex flex-wrap gap-1.5">
                  {RATIO_PRESETS.map((pr) => (
                    <button
                      key={pr.id}
                      type="button"
                      onClick={() => {
                        if (pr.id === "only_916") {
                          setMultiRatioEnabled(false)
                        } else {
                          setRatioWeights(pr.weights)
                        }
                      }}
                      className="rounded border border-[#2E2E2E] bg-[#242424] px-2 py-1 text-[11px] text-[#D4D4D4] hover:border-[#525252] cursor-pointer"
                    >
                      {pr.label}
                    </button>
                  ))}
                </div>
                <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
                  {RATIO_KEYS.map((rk) => (
                    <label
                      key={rk}
                      className="flex flex-col items-center gap-1 rounded border border-[#2A2A2A] bg-[#161616] p-1.5 text-[11px] text-[#A3A3A3]"
                    >
                      <span className="font-mono-tech text-[#FAFAFA]">{rk}</span>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={ratioWeights[rk]}
                        onChange={(e) =>
                          setRatioWeights((prev) => ({
                            ...prev,
                            [rk]: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                          }))
                        }
                        className="h-7 w-full rounded border border-[#2E2E2E] bg-[#222222] text-center font-mono-tech text-xs text-[#F5F5F5]"
                      />
                    </label>
                  ))}
                </div>
              </>
            )}
          </div>

          {/* Ref config summary (factory defaults) */}
          <div className="flex flex-col gap-2 rounded-md border border-[#2A2A2A] bg-[#1C1C1C] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-[#F5F5F5]">
                Cấu hình Ref (theo cài đặt gốc)
              </span>
              <StudioBadge tone="neutral" label="Ref → Prompt · 1:1 Unique" />
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-[11px] text-[#A3A3A3]">
                <span>Reverse Prompt Preset</span>
                <select
                  value={reversePreset}
                  onChange={(e) => setReversePreset(e.target.value)}
                  className="h-8 rounded border border-[#2E2E2E] bg-[#222222] px-2 text-xs text-[#F5F5F5]"
                >
                  <option value="editorial_vibe_lock">Editorial · Vibe Lock</option>
                  <option value="pose_study_lock">Pose Study · Lock Geometry</option>
                  <option value="headshot_commercial">Headshot · Clean Commercial</option>
                  <option value="full_scene_remix">Full Scene Remix</option>
                </select>
              </label>
              <div className="flex flex-col justify-center gap-1.5 text-[11px] text-[#D4D4D4]">
                <label className="flex items-center justify-between gap-2">
                  <span>Khớp chiều ảnh ref gốc</span>
                  <Switch
                    checked={matchRefOrientation}
                    onCheckedChange={(v) => setMatchRefOrientation(v)}
                  />
                </label>
                <label className="flex items-center justify-between gap-2">
                  <span>Trộn trục biến thể</span>
                  <Switch
                    checked={mixVariationAxes}
                    onCheckedChange={(v) => setMixVariationAxes(v)}
                  />
                </label>
              </div>
            </div>
          </div>

          {/* Live estimate & Submit */}
          <div className="mt-auto flex flex-col gap-2.5 rounded-md border border-[#2E2E2E] bg-[#121212] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="text-[#A3A3A3]">
                <strong className="text-[#FAFAFA]">{selectedList.length}</strong> tag ×{" "}
                <strong className="text-[#FAFAFA]">{targetCount}</strong> ảnh ={" "}
                <strong className="text-emerald-400">{totalShots.toLocaleString()}</strong> ảnh
              </span>
              <span className="font-mono-tech text-[11px] text-[#8A8A8A]">
                ~{estHours.toFixed(1)}h ({effectiveSlots} slot Muse)
              </span>
            </div>
            <div className="flex flex-wrap gap-2">
              <StudioButton
                variant="primary"
                loading={submitting}
                disabled={selectedList.length === 0}
                onClick={() => handleSubmit(true)}
                icon={<Lightning size={14} />}
                className="flex-1"
              >
                Chạy YOLO ngay ({selectedList.length} job)
              </StudioButton>
              <StudioButton
                variant="secondary"
                loading={submitting}
                disabled={selectedList.length === 0}
                onClick={() => handleSubmit(false)}
              >
                Chỉ tạo hàng đợi
              </StudioButton>
            </div>
          </div>
        </section>
      </div>

      {/* Live YOLO Queue Panel */}
      {yoloQueueJobs.length > 0 && (
        <section className="flex flex-col gap-3 rounded-lg border border-[#2A2A2A] bg-[#161616] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Hàng đợi YOLO hiện tại ({yoloQueueJobs.length} job)
              </h2>
              <p className="text-[11px] text-[#737373]">
                Chỉ hiển thị các job Full-Auto Ref → Prompt — không lẫn các job cũ thủ công/Gemini.
              </p>
            </div>
          </div>
          <div className="flex max-h-[320px] flex-col divide-y divide-[#222222] overflow-y-auto rounded-md border border-[#262626] bg-[#121212]">
            {yoloQueueJobs.map((j) => {
              const done = j.counts?.completed ?? 0
              const failed = j.counts?.failed ?? 0
              const total = j.counts?.total ?? j.target_count
              const isRun = j.status === "running"
              const busy = rowBusyId === j.id
              return (
                <div
                  key={j.id}
                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-[#1A1A1A]"
                >
                  <button
                    type="button"
                    onClick={() => onSelectJob?.(j, "run")}
                    className="flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer"
                  >
                    <span className="font-mono-tech text-[11px] text-[#737373]">
                      #{j.id}
                    </span>
                    <span className="truncate font-medium text-[#F5F5F5]">
                      {j.theme}
                    </span>
                    <StudioBadge
                      tone={isRun ? "sky" : "amber"}
                      label={isRun ? "Running" : "Paused"}
                    />
                    <span className="font-mono-tech text-[11px] text-[#A3A3A3]">
                      {done}/{total}
                    </span>
                    {failed > 0 && (
                      <StudioBadge tone="rose" label={`${failed} lỗi`} />
                    )}
                  </button>
                  <div className="flex items-center gap-1.5">
                    {failed > 0 && (
                      <StudioButton
                        variant="secondary"
                        loading={busy}
                        onClick={() => handleRowAction(j.id, "retry")}
                        className="h-7 px-2 text-[11px]"
                      >
                        Retry lỗi
                      </StudioButton>
                    )}
                    {isRun ? (
                      <StudioButton
                        variant="secondary"
                        loading={busy}
                        onClick={() => handleRowAction(j.id, "pause")}
                        icon={<Pause size={11} />}
                        className="h-7 px-2 text-[11px]"
                      >
                        Pause
                      </StudioButton>
                    ) : (
                      <StudioButton
                        variant="secondary"
                        loading={busy}
                        onClick={() => handleRowAction(j.id, "resume")}
                        icon={<Play size={11} />}
                        className="h-7 px-2 text-[11px]"
                      >
                        Resume
                      </StudioButton>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        </section>
      )}
    </div>
  )
}
