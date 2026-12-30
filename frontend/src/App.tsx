import * as React from "react"
import { StudioLayout } from "@/components/layout/StudioLayout"
import { CreateScreen } from "@/components/studio/CreateScreen"
import { YoloBatchScreen } from "@/components/studio/YoloBatchScreen"
import { PlanScreen } from "@/components/studio/PlanScreen"
import { RunScreen } from "@/components/studio/RunScreen"
import { GalleryScreen } from "@/components/studio/GalleryScreen"
import { SettingsPanel } from "@/components/settings/SettingsPanel"
import {
  addGenerationTurn,
  bulkDeleteGenerations,
  bulkDeleteReferences,
  cancelJob,
  createJob,
  deleteGeneration,
  deleteJob,
  deleteReference,
  autoCuratePinterestReferences,
  discoverPinterestReferences,
  launchPinterestCdp,
  fetchActivityLogs,
  fetchJob,
  fetchJobs,
  fetchReferences,
  fetchSystemStatus,
  launchCdpBrowser,
  mapJobTagsFromCsv,
  openExportFolder,
  pauseJob,
  pickExportFolder,
  reconcileJobExportFolder,
  regenerateAllJobMetadata,
  removeJobWatermarks,
  replanJob,
  rewriteJobPlanPrompts,
  resetWorkspace,
  resumeJob,
  retryFailedTurns,
  retryGeneration,
  retryGenerationMetadata,
  skipGeneration,
  startJob,
  updateGeneration,
  updateJob,
  updateStudioSettings,
  uploadReferenceFiles,
  type ActivityLog,
  type AutoCurateReferencesPayload,
  type CreateJobPayload,
  type ImageSetJob,
  type MetadataExportMode,
  type ReferenceItem,
  type ReferenceModeProfile,
  type RetryShotOptions,
  type StudioSettings,
  type StudioTab,
  type SystemStatusResponse,
  type TurnVariationAxes,
} from "@/services/studioApi"

function isSameJobSnapshot(prev: ImageSetJob, next: ImageSetJob): boolean {
  const prevGens = prev.generations || []
  const nextGens = next.generations || []
  if (
    prev.id !== next.id ||
    prev.updated_at !== next.updated_at ||
    prev.status !== next.status ||
    prev.current_step !== next.current_step ||
    prev.error !== next.error ||
    prev.active_cdp_slot !== next.active_cdp_slot ||
    prev.include_prompt_csv !== next.include_prompt_csv ||
    prev.auto_map_tags !== next.auto_map_tags ||
    prev.metadata_export_mode !== next.metadata_export_mode ||
    prev.category !== next.category ||
    prev.primary_tag !== next.primary_tag ||
    prev.theme !== next.theme ||
    prevGens.length !== nextGens.length
  ) {
    return false
  }
  for (let i = 0; i < prevGens.length; i++) {
    const pg = prevGens[i]
    const ng = nextGens[i]
    if (
      !ng ||
      pg.id !== ng.id ||
      pg.updated_at !== ng.updated_at ||
      pg.status !== ng.status ||
      pg.error !== ng.error ||
      pg.title !== ng.title ||
      pg.aspect_ratio !== ng.aspect_ratio ||
      pg.duplicate_warning !== ng.duplicate_warning ||
      pg.is_peak !== ng.is_peak ||
      pg.is_locked !== ng.is_locked ||
      pg.image_file !== ng.image_file ||
      pg.md5 !== ng.md5
    ) {
      return false
    }
  }
  return true
}

function mergeSystemStatusPreservingSettings(
  prev: SystemStatusResponse | null,
  next: SystemStatusResponse
): SystemStatusResponse {
  if (!prev) return next
  const sameSettings =
    JSON.stringify(prev.settings) === JSON.stringify(next.settings)
  const sameProfiles =
    JSON.stringify(prev.reference_profiles) ===
    JSON.stringify(next.reference_profiles)
  if (!sameSettings && !sameProfiles) return next
  return {
    ...next,
    settings: sameSettings ? prev.settings : next.settings,
    reference_profiles: sameProfiles
      ? prev.reference_profiles
      : next.reference_profiles,
  }
}

const ACTIVE_JOB_STORAGE_KEY = "studio_active_job_id"

const DEFAULT_CAPTION_PROMPT_FALLBACK =
  "Write a catchy, aesthetic Pinterest Pin Title, an engaging social hook Caption, a 2-3 sentence SEO-friendly Description that inspires saves and clicks, and 6-10 relevant trending Hashtags tailored to this image for uploading to Pinterest and visual platforms."

export function App() {
  const [activeTab, setActiveTab] = React.useState<StudioTab>("create")
  const [status, setStatus] = React.useState<SystemStatusResponse | null>(null)
  const [jobs, setJobs] = React.useState<ImageSetJob[]>([])
  const [activeJobId, setActiveJobId] = React.useState<number | null>(() => {
    const saved = localStorage.getItem(ACTIVE_JOB_STORAGE_KEY)
    return saved ? Number(saved) : null
  })
  const [editingJobId, setEditingJobId] = React.useState<number | null>(null)
  const [references, setReferences] = React.useState<ReferenceItem[]>([])
  const [logs, setLogs] = React.useState<ActivityLog[]>([])
  const [notice, setNotice] = React.useState<{
    tone: "emerald" | "amber" | "rose" | "sky" | "neutral"
    message: string
  } | null>(null)

  const activeJobIdRef = React.useRef<number | null>(activeJobId)
  React.useEffect(() => {
    activeJobIdRef.current = activeJobId
  }, [activeJobId])

  const activeJob = React.useMemo(() => {
    if (activeJobId) {
      const found = jobs.find((j) => j.id === activeJobId)
      if (found) return found
    }
    return jobs[0] || null
  }, [jobs, activeJobId])

  const editingJob = React.useMemo(() => {
    if (!editingJobId) return null
    return jobs.find((j) => j.id === editingJobId) || null
  }, [jobs, editingJobId])

  const runningJobIds = React.useMemo(
    () => jobs.filter((j) => j.status === "running").map((j) => j.id),
    [jobs]
  )
  const runningJobsKey = runningJobIds.join(",")
  const runningJobId = runningJobIds[0] ?? null

  const syncJobInListOnly = (updated: ImageSetJob) => {
    setJobs((prev) => {
      const existing = prev.find((j) => j.id === updated.id)
      if (!existing) return [updated, ...prev]
      if (isSameJobSnapshot(existing, updated)) return prev
      return prev.map((j) => (j.id === updated.id ? updated : j))
    })
  }

  const selectJobAndRemember = React.useCallback(
    async (job: ImageSetJob, targetTab?: StudioTab) => {
      setActiveJobId(job.id)
      localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, String(job.id))
      if (targetTab) {
        setActiveTab(targetTab)
      }
      // Hydrate full generations + logs when switching to a summary job loaded with include_generations=false
      try {
        const [fullJob, jobLogs] = await Promise.all([
          job.generations.length === 0 && job.counts.total > 0
            ? fetchJob(job.id)
            : Promise.resolve(job),
          fetchActivityLogs(job.id),
        ])
        syncJobInListOnly(fullJob)
        setLogs(jobLogs)
      } catch {
        // ignore transient errors
      }
    },
    []
  )

  const refreshAll = React.useCallback(async () => {
    try {
      const [sys, jobSummaryList, refList] = await Promise.all([
        fetchSystemStatus(),
        fetchJobs(false),
        fetchReferences(),
      ])
      setStatus((prev) => mergeSystemStatusPreservingSettings(prev, sys))
      setReferences((prev) =>
        JSON.stringify(prev) === JSON.stringify(refList) ? prev : refList
      )

      const targetId = activeJobIdRef.current || jobSummaryList[0]?.id
      let hydratedTarget: ImageSetJob | null = null
      if (targetId) {
        try {
          hydratedTarget = await fetchJob(targetId)
        } catch {
          hydratedTarget = null
        }
      }

      setJobs((prev) => {
        let anyChanged = prev.length !== jobSummaryList.length
        const nextList = jobSummaryList.map((summaryJob, idx) => {
          const existing = prev.find((p) => p.id === summaryJob.id)
          if (hydratedTarget && summaryJob.id === hydratedTarget.id) {
            if (existing && isSameJobSnapshot(existing, hydratedTarget)) {
              if (prev[idx]?.id !== existing.id) anyChanged = true
              return existing
            }
            anyChanged = true
            return hydratedTarget
          }
          if (
            existing &&
            existing.generations.length > 0 &&
            existing.updated_at === summaryJob.updated_at &&
            existing.status === summaryJob.status
          ) {
            if (prev[idx]?.id !== existing.id) anyChanged = true
            return existing
          }
          anyChanged = true
          return summaryJob
        })
        return anyChanged ? nextList : prev
      })

      if (targetId) {
        const jobLogs = await fetchActivityLogs(targetId)
        setLogs(jobLogs)
      }
    } catch {
      // Keep UI responsive if server is restarting
    }
  }, [])

  React.useEffect(() => {
    refreshAll()
  }, [refreshAll])

  // Lightweight polling during active runs (all running jobs up to 4 slots + system slot status)
  React.useEffect(() => {
    if (runningJobsKey) {
      const targetIds = runningJobsKey
        .split(",")
        .map((s) => Number(s))
        .filter((n) => Number.isFinite(n) && n > 0)
      const interval = setInterval(async () => {
        try {
          const activeId = activeJobIdRef.current || targetIds[0]
          const [nextStatus, activeLogs, ...freshJobs] = await Promise.all([
            fetchSystemStatus().catch(() => null),
            activeId ? fetchActivityLogs(activeId).catch(() => null) : Promise.resolve(null),
            ...targetIds.map((id) => fetchJob(id).catch(() => null)),
          ])
          if (nextStatus) {
            setStatus((prev) =>
              mergeSystemStatusPreservingSettings(prev, nextStatus)
            )
          }
          for (const fj of freshJobs) {
            if (fj) syncJobInListOnly(fj)
          }
          if (activeLogs) {
            setLogs(activeLogs)
          }
        } catch {
          // ignore
        }
      }, 1800)
      return () => clearInterval(interval)
    }

    const idleInterval = setInterval(refreshAll, 10000)
    return () => clearInterval(idleInterval)
  }, [runningJobsKey, refreshAll])

  const updateJobInState = (updated: ImageSetJob) => {
    syncJobInListOnly(updated)
    setActiveJobId(updated.id)
    localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, String(updated.id))
  }

  const handleUploadReferences = async (files: File[]) => {
    try {
      const uploaded = await uploadReferenceFiles(files)
      const allRefs = await fetchReferences()
      setReferences(allRefs)
      setNotice({
        tone: "emerald",
        message: `Uploaded ${uploaded.length} reference image(s).`,
      })
      return uploaded
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to upload reference images.",
      })
      return []
    }
  }

  const handleDiscoverPinterest = async (queryOrUrl: string, limit: number) => {
    try {
      const res = await discoverPinterestReferences(queryOrUrl, limit)
      const allRefs = await fetchReferences()
      setReferences(allRefs)
      setNotice({
        tone: res.auth_required ? "amber" : res.count > 0 ? "emerald" : "amber",
        message: res.auth_required
          ? res.auth_message || "Pinterest requires sign-in on Chrome :9226."
          : res.count > 0
            ? `Found ${res.count} Pinterest candidate image(s) for ${res.input_info.label}.`
            : `No Pinterest candidates found for ${res.input_info.label}. Try another keyword or upload local references.`,
      })
      return res.references
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Pinterest discovery failed.",
      })
      return []
    }
  }

  const handleAutoCuratePinterest = async (
    payload: AutoCurateReferencesPayload
  ) => {
    try {
      const res = await autoCuratePinterestReferences(payload)
      const allRefs = await fetchReferences()
      setReferences(allRefs)
      if (res.auth_required) {
        setNotice({
          tone: "amber",
          message:
            res.auth_message ||
            "Pinterest requires login/verification in the dedicated Chrome :9226 window.",
        })
      } else {
        setNotice({
          tone: res.count > 0 ? "emerald" : "amber",
          message:
            res.count > 0
              ? `Auto-Curated ${res.count} clean ref(s) (source=${res.discovery_via}, curator=${res.curated_via}, harvested=${res.harvested_count}, filtered=${res.mechanical_kept}).`
              : `No clean Pinterest refs found for '${payload.query_or_url}'.`,
        })
      }
      return res.references
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error ? err.message : "Auto-Curate Pinterest failed.",
      })
      return []
    }
  }

  const handleLaunchPinterestCdp = async (forceRestart = false) => {
    try {
      const res = await launchPinterestCdp(forceRestart)
      setNotice({
        tone: res.launched || res.already_running ? "emerald" : "amber",
        message: res.message,
      })
      const fresh = await fetchSystemStatus()
      setStatus(fresh)
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error
            ? err.message
            : "Failed to launch Pinterest Chrome :9226.",
      })
    }
  }

  const handleDeleteReference = async (refId: number) => {
    try {
      await deleteReference(refId)
      setReferences((prev) => prev.filter((r) => r.id !== refId))
      if (activeJobIdRef.current) {
        const refreshed = await fetchJob(activeJobIdRef.current).catch(() => null)
        if (refreshed) syncJobInListOnly(refreshed)
      }
      setNotice({
        tone: "emerald",
        message: `Deleted reference #${refId}.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to delete reference.",
      })
    }
  }

  const handleBulkDeleteReferences = async (options: {
    reference_ids?: number[]
    source_type?: "local_upload" | "pinterest"
    delete_all?: boolean
  }) => {
    try {
      const res = await bulkDeleteReferences(options)
      const freshRefs = await fetchReferences()
      setReferences(freshRefs)
      if (activeJobIdRef.current) {
        const refreshed = await fetchJob(activeJobIdRef.current).catch(() => null)
        if (refreshed) syncJobInListOnly(refreshed)
      }
      setNotice({
        tone: "emerald",
        message: `Deleted ${res.deleted_count} reference image(s) cleanly.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error ? err.message : "Failed to bulk-delete references.",
      })
    }
  }

  const handleCreateJob = async (payload: CreateJobPayload) => {
    try {
      const created = await createJob(payload)
      setEditingJobId(null)
      try {
        sessionStorage.removeItem("studio_create_draft_v2")
      } catch {
        // ignore
      }
      updateJobInState(created)
      if (payload.auto_start) {
        setActiveTab("run")
        setNotice({
          tone: "sky",
          message: `Created set "${created.theme}" and started sequential generation.`,
        })
      } else {
        setActiveTab("plan")
        setNotice({
          tone: "emerald",
          message: `Planned ${created.generations.length} variations for "${created.theme}". Review or edit before starting.`,
        })
      }
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not create image set.",
      })
    }
  }

  const handleBackToSetup = async (targetJob: ImageSetJob) => {
    try {
      let fresh = targetJob
      if (targetJob.status === "running") {
        fresh = await pauseJob(targetJob.id)
      } else {
        fresh = await fetchJob(targetJob.id).catch(() => targetJob)
      }
      updateJobInState(fresh)
      setActiveJobId(fresh.id)
      setEditingJobId(fresh.id)
      setActiveTab("create")
      setNotice({
        tone: "sky",
        message: `Loaded set #${fresh.id} ("${fresh.theme}") into Step 1 — edit any setting and save in-place.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not load set into Step 1.",
      })
    }
  }

  const handleSaveEditedJob = async (
    jobId: number,
    payload: CreateJobPayload,
    startImmediately: boolean
  ) => {
    try {
      const updated = await updateJob(jobId, {
        ...payload,
        replan_unlocked: true,
      })
      updateJobInState(updated)
      setEditingJobId(null)
      if (startImmediately) {
        const started = await startJob(jobId)
        updateJobInState(started)
        setActiveTab("run")
        setNotice({
          tone: "sky",
          message: `Updated set #${jobId} and resumed generation.`,
        })
      } else {
        setActiveTab("plan")
        setNotice({
          tone: "emerald",
          message: `Updated set #${jobId} ("${updated.theme}") and recalculated planned variations.`,
        })
      }
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to update image set.",
      })
    }
  }

  const handleSaveReferenceProfiles = async (
    profiles: Record<string, Partial<ReferenceModeProfile>>
  ) => {
    try {
      await updateStudioSettings({ reference_mode_profiles: profiles })
      await refreshAll()
      setNotice({
        tone: "emerald",
        message:
          Object.keys(profiles).length > 0
            ? "Saved customized Reference Mode settings."
            : "Restored Reference Mode settings to factory defaults.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error
            ? err.message
            : "Failed to save Reference Mode customization.",
      })
    }
  }

  const handleUpdateJob = async (
    jobId: number,
    updates: Partial<CreateJobPayload>
  ) => {
    try {
      const updated = await updateJob(jobId, updates)
      updateJobInState(updated)
      const modeMsg = updates.metadata_export_mode
        ? `Export mode switched to ${updates.metadata_export_mode.toUpperCase()} and synced on disk.`
        : updates.export_image_format
          ? `Image export format set to ${updates.export_image_format.toUpperCase()} for generated outputs.`
          : `Updated set #${jobId} settings.`
      setNotice({
        tone: "emerald",
        message: modeMsg,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to update set.",
      })
    }
  }

  const handleSwitchJobExportMode = async (
    jobId: number,
    mode: MetadataExportMode
  ) => {
    await handleUpdateJob(jobId, { metadata_export_mode: mode })
  }

  const handleRegenerateAllMetadata = async (
    jobId: number,
    useBrowserTurn: boolean
  ) => {
    try {
      const updated = await regenerateAllJobMetadata(jobId, useBrowserTurn)
      updateJobInState(updated)
      setNotice({
        tone: "emerald",
        message: useBrowserTurn
          ? "Generated fresh Pinterest Captions & Descriptions via AI Browser (:9222) and synced files."
          : "Generated fresh Pinterest SEO Captions & Descriptions for all images in set.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error
            ? err.message
            : "Could not regenerate captions.",
      })
    }
  }

  const handleMapJobTags = async (jobId: number) => {
    try {
      const res = await mapJobTagsFromCsv(jobId, { overwrite_existing: true })
      updateJobInState(res.job)
      setNotice({
        tone: "emerald",
        message: `Mapped CSV tags for ${res.mapped_count} image(s) & synced pin-import.csv.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to map CSV tags.",
      })
    }
  }

  const handleRemoveWatermarks = async (jobId: number) => {
    try {
      const res = await removeJobWatermarks(jobId)
      updateJobInState(res.job)
      setNotice({
        tone: res.cleaned_count > 0 ? "emerald" : "sky",
        message:
          res.cleaned_count > 0
            ? `Removed Gemini watermarks on ${res.cleaned_count} image(s) (${res.skipped_count} skipped as already clean).`
            : `All ${res.skipped_count} image(s) already clean — no Gemini watermark detected.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error ? err.message : "Failed to remove watermarks.",
      })
    }
  }

  const handleReplanJob = async (jobId: number) => {
    try {
      const updated = await replanJob(jobId)
      updateJobInState(updated)
      setNotice({
        tone: "emerald",
        message: "Regenerated unlocked variations with fresh axes.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to replan set.",
      })
    }
  }

  const handleRewriteJobPrompts = async (jobId: number) => {
    try {
      const res = await rewriteJobPlanPrompts(jobId, {
        use_browser_turn: true,
        chunk_size: 15,
      })
      if (res.job) {
        updateJobInState(res.job)
      }
      if (res.rewritten_count > 0) {
        setNotice({
          tone: "emerald",
          message: `AI rewrote ${res.rewritten_count}/${res.total_candidates} unlocked planned prompt(s) via ${res.source}.`,
        })
      } else {
        setNotice({
          tone: "amber",
          message:
            res.errors?.[0] ||
            "No unlocked planned prompts were rewritten. Check AI API key or CDP session.",
        })
      }
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error ? err.message : "Failed to AI-rewrite plan prompts.",
      })
    }
  }

  const handleAddTurn = async (jobId: number) => {
    try {
      const updated = await addGenerationTurn(jobId, {})
      updateJobInState(updated)
      setNotice({
        tone: "emerald",
        message: "Added new variation shot to plan.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to add shot.",
      })
    }
  }

  const handleUpdateGeneration = async (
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
    }
  ) => {
    try {
      const res = await updateGeneration(genId, updates)
      updateJobInState(res.job)
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to save changes.",
      })
    }
  }

  const handleDeleteGeneration = async (genId: number) => {
    try {
      const updated = await deleteGeneration(genId)
      updateJobInState(updated)
      setNotice({
        tone: "emerald",
        message: "Deleted image, renamed remaining files (-1..N) & updated pin-import.csv.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not delete shot.",
      })
    }
  }

  const handleBulkDeleteGenerations = async (jobId: number, genIds: number[]) => {
    try {
      const res = await bulkDeleteGenerations(jobId, genIds)
      updateJobInState(res.job)
      setNotice({
        tone: "emerald",
        message: `Deleted ${res.deleted_count} image(s), re-sequenced folder files & synced pin-import.csv.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error ? err.message : "Could not bulk-delete images.",
      })
    }
  }

  const handleReconcileJobFolder = async (jobId: number) => {
    try {
      const res = await reconcileJobExportFolder(jobId)
      if (res.job) {
        updateJobInState(res.job)
      }
      setNotice({
        tone: "emerald",
        message:
          res.removed_missing > 0 || res.reindexed > 0
            ? `Synced folder & pin-import.csv (removed ${res.removed_missing} deleted file(s), renamed ${res.reindexed} file(s)).`
            : "Folder images and pin-import.csv are 100% in sync.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message:
          err instanceof Error ? err.message : "Failed to sync folder & CSV.",
      })
    }
  }

  const handleStartJob = async (jobId: number) => {
    try {
      const updated = await startJob(jobId)
      updateJobInState(updated)
      setActiveTab("run")
      setNotice({
        tone: "sky",
        message: `Started sequential generation for "${updated.theme}".`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not start job.",
      })
    }
  }

  const handlePauseJob = async (jobId: number) => {
    try {
      const updated = await pauseJob(jobId)
      updateJobInState(updated)
      setNotice({
        tone: "amber",
        message: "Paused sequential run. Completed images are safely saved.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to pause run.",
      })
    }
  }

  const handleResumeJob = async (jobId: number) => {
    try {
      const updated = await resumeJob(jobId)
      updateJobInState(updated)
      setNotice({
        tone: "sky",
        message: "Resumed sequential generation.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to resume run.",
      })
    }
  }

  const handleCancelJob = async (jobId: number) => {
    try {
      const updated = await cancelJob(jobId)
      updateJobInState(updated)
      setNotice({
        tone: "amber",
        message: "Cancelled remaining planned turns. Completed images are preserved.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to cancel run.",
      })
    }
  }

  const handleRetryFailed = async (jobId: number) => {
    try {
      const updated = await retryFailedTurns(jobId)
      updateJobInState(updated)
      setNotice({
        tone: "sky",
        message: "Queued failed/cancelled turns for retry.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to queue retry.",
      })
    }
  }

  const handleRetrySingleTurn = async (
    genId: number,
    mutateOrOpts: boolean | RetryShotOptions
  ) => {
    try {
      const res = await retryGeneration(genId, mutateOrOpts)
      updateJobInState(res.job)
      setActiveTab((prev) => (prev === "run" ? prev : "run"))
      const isStrong =
        typeof mutateOrOpts === "object" && Boolean(mutateOrOpts.strong_anti_clone)
      const isMutate =
        typeof mutateOrOpts === "boolean"
          ? mutateOrOpts
          : Boolean(mutateOrOpts.mutate_axes)
      setNotice({
        tone: "sky",
        message: isStrong
          ? "Đã tạo bố cục chống giống mới & xếp hàng ưu tiên vẽ lại ngay sau tấm hiện tại."
          : isMutate
            ? "Đã xoay trục biến thiên mới & xếp hàng ưu tiên vẽ lại ngay."
            : "Đã xếp hàng ưu tiên vẽ lại ngay lượt kế tiếp.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to retry turn.",
      })
    }
  }

  const handleSkipTurn = async (genId: number) => {
    try {
      const res = await skipGeneration(genId)
      updateJobInState(res.job)
      setNotice({
        tone: "amber",
        message: "Deferred current shot to end of set — pipeline moved immediately to next shot.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not defer shot.",
      })
    }
  }

  const handleRetryMetadata = async (genId: number, useBrowserTurn: boolean) => {
    try {
      const res = await retryGenerationMetadata(genId, useBrowserTurn)
      updateJobInState(res.job)
      setNotice({
        tone: "emerald",
        message: useBrowserTurn
          ? "Generated Pin Caption & Description via AI Browser prompt and synced files."
          : "Updated Pin Caption & Description and synced files.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to regenerate metadata.",
      })
    }
  }

  const handleOpenFolder = async (jobId: number) => {
    try {
      const res = await openExportFolder(jobId)
      setNotice({
        tone: "emerald",
        message: `Opened export folder: ${res.export_dir}`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not open folder.",
      })
    }
  }

  const handlePickExportFolder = async (jobId?: number): Promise<string | null> => {
    try {
      const res = await pickExportFolder(jobId, true)
      if (res.cancelled || !res.path) return null
      if (res.settings) {
        setStatus((prev) => (prev ? { ...prev, settings: res.settings! } : prev))
      }
      if (res.job) {
        updateJobInState(res.job)
      }
      setNotice({
        tone: "emerald",
        message: jobId
          ? `Moved set #${jobId} export location to: ${res.job?.export_dir || res.path}`
          : `Selected export root folder: ${res.path}`,
      })
      return res.path
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Could not pick folder.",
      })
      return null
    }
  }

  const handleSaveExportRoot = async (dir: string) => {
    try {
      const saved = await updateStudioSettings({ export_root_dir: dir })
      setStatus((prev) => (prev ? { ...prev, settings: saved } : prev))
      setNotice({
        tone: "emerald",
        message: `Default export folder updated to: ${saved.export_root_dir}`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Invalid export folder path.",
      })
    }
  }

  const handleDeleteJob = async (jobId: number, deleteFiles: boolean) => {
    try {
      await deleteJob(jobId, deleteFiles)
      if (editingJobId === jobId) {
        setEditingJobId(null)
      }
      const remaining = await fetchJobs()
      setJobs(remaining)
      const nextId = remaining[0]?.id || null
      setActiveJobId(nextId)
      if (nextId) {
        localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, String(nextId))
      } else {
        localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
      }
      setNotice({
        tone: "emerald",
        message: `Removed set #${jobId} from workspace history.`,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to delete set.",
      })
    }
  }

  const handleLaunchCdp = async (
    engine = "gemini",
    forceRestart = false,
    slotId = 1
  ) => {
    try {
      const res = await launchCdpBrowser(engine, forceRestart, slotId)
      await refreshAll()
      setNotice({
        tone: res.launched ? "emerald" : "rose",
        message: res.message,
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to launch AI browser.",
      })
    }
  }

  const handleSaveSettings = async (updates: Partial<StudioSettings>) => {
    try {
      const saved = await updateStudioSettings(updates)
      setStatus((prev) => (prev ? { ...prev, settings: saved } : prev))
      await refreshAll()
      setNotice({
        tone: "emerald",
        message: "Saved Studio settings.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to save Studio settings.",
      })
    }
  }

  const handleResetWorkspace = async (opts: {
    clear_references: boolean
    delete_exports: boolean
  }) => {
    try {
      await resetWorkspace(opts)
      localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY)
      setActiveJobId(null)
      await refreshAll()
      setActiveTab("create")
      setNotice({
        tone: "emerald",
        message: "Workspace history reset cleanly.",
      })
    } catch (err) {
      setNotice({
        tone: "rose",
        message: err instanceof Error ? err.message : "Failed to reset workspace.",
      })
    }
  }

  // Refresh active job when switching to Plan, Run, or Gallery
  const handleSelectTab = async (tab: StudioTab) => {
    setActiveTab(tab)
    if (activeJobId && ["plan", "run", "gallery"].includes(tab)) {
      try {
        const fresh = await fetchJob(activeJobId)
        updateJobInState(fresh)
      } catch {
        // ignore
      }
    }
  }

  return (
    <StudioLayout
      activeTab={activeTab}
      onSelectTab={handleSelectTab}
      status={status}
      jobs={jobs}
      activeJob={activeJob}
      onSelectJob={(job, tab) => selectJobAndRemember(job, tab)}
      onDeleteJob={handleDeleteJob}
      onSwitchJobExportMode={handleSwitchJobExportMode}
      onOpenFolder={handleOpenFolder}
      onChangeJobFolder={async (jid) => {
        await handlePickExportFolder(jid)
      }}
      notice={notice}
      onDismissNotice={() => setNotice(null)}
      onLaunchCdp={handleLaunchCdp}
    >
      {activeTab === "create" && (
        <CreateScreen
          providers={status?.providers || []}
          presets={status?.presets || []}
          captionStylePresets={status?.caption_style_presets || []}
          defaultCaptionPrompt={
            status?.default_caption_prompt || DEFAULT_CAPTION_PROMPT_FALLBACK
          }
          aspectRatios={status?.aspect_ratios || ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"]}
          metadataLanguages={
            status?.metadata_languages || ["English", "Vietnamese"]
          }
          picassyCategories={status?.picassy_categories || []}
          cdpSlots={status?.cdp_slots || []}
          pinterestCdp={status?.pinterest_cdp || null}
          settings={status?.settings || null}
          references={references}
          recentJobs={jobs}
          onUploadReferences={handleUploadReferences}
          onDiscoverPinterest={handleDiscoverPinterest}
          onAutoCuratePinterest={handleAutoCuratePinterest}
          onLaunchPinterestCdp={handleLaunchPinterestCdp}
          onDeleteReference={handleDeleteReference}
          onBulkDeleteReferences={handleBulkDeleteReferences}
          onCreateJob={handleCreateJob}
          onSelectJob={(job, tab) => selectJobAndRemember(job, tab)}
          onDeleteJob={handleDeleteJob}
          onPickExportFolder={() => handlePickExportFolder()}
          onSaveExportRoot={handleSaveExportRoot}
          editingJob={editingJob}
          referenceProfiles={status?.reference_profiles}
          factoryReferenceProfiles={status?.factory_reference_profiles}
          onSaveReferenceProfiles={handleSaveReferenceProfiles}
          onSaveEditedJob={handleSaveEditedJob}
          onCancelEditingJob={() => setEditingJobId(null)}
        />
      )}

      {activeTab === "yolo" && (
        <YoloBatchScreen
          providers={status?.providers || []}
          picassyCategories={status?.picassy_categories || []}
          cdpSlots={status?.cdp_slots || []}
          pinterestCdp={status?.pinterest_cdp || null}
          jobs={jobs}
          exportRootDir={status?.settings?.export_root_dir || ""}
          onSelectJob={(job, tab) => selectJobAndRemember(job, tab)}
          onQueueCompleted={async (res) => {
            await refreshAll()
            const tone = res.created_count > 0 ? "emerald" : "amber"
            const skipNote =
              res.skipped_existing.length > 0
                ? ` (bỏ qua ${res.skipped_existing.length} tag đã có)`
                : ""
            setNotice({
              tone,
              message: `YOLO Batch: đã tạo ${res.created_count} job${skipNote}.`,
            })
            if (res.created_job_ids.length > 0) {
              const firstId = res.created_job_ids[0]
              setActiveJobId(firstId)
              localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, String(firstId))
              setActiveTab("run")
            }
          }}
          onQueueStateChanged={async (msg, tone = "neutral") => {
            await refreshAll()
            setNotice({ tone, message: msg })
          }}
        />
      )}

      {activeTab === "plan" && (
        <PlanScreen
          job={activeJob}
          presets={status?.presets || []}
          picassyCategories={status?.picassy_categories || []}
          cdpSlots={status?.cdp_slots || []}
          referenceProfiles={status?.reference_profiles}
          allReferences={references}
          onNavigateTab={handleSelectTab}
          onBackToSetup={(j) => void handleBackToSetup(j)}
          onUpdateJob={handleUpdateJob}
          onDeleteJob={handleDeleteJob}
          onReplanJob={handleReplanJob}
          onRewritePlanPrompts={handleRewriteJobPrompts}
          onAddTurn={handleAddTurn}
          onUpdateGeneration={handleUpdateGeneration}
          onDeleteGeneration={handleDeleteGeneration}
          onStartJob={handleStartJob}
        />
      )}

      {activeTab === "run" && (
        <RunScreen
          job={activeJob}
          providers={status?.providers || []}
          cdpSlots={status?.cdp_slots || []}
          allReferences={references}
          logs={logs}
          onNavigateTab={handleSelectTab}
          onStartJob={handleStartJob}
          onPauseJob={handlePauseJob}
          onResumeJob={handleResumeJob}
          onCancelJob={handleCancelJob}
          onRetryFailed={handleRetryFailed}
          onRetrySingleTurn={handleRetrySingleTurn}
          onUpdateGeneration={handleUpdateGeneration}
          onUpdateJob={handleUpdateJob}
          onJobSynced={(updatedJob) => updateJobInState(updatedJob)}
          onSkipTurn={handleSkipTurn}
          onEnableSlot={(slotId) => {
            const activeModel =
              activeJob?.model || status?.settings?.default_model || ""
            const activeCdpEngine = activeModel.startsWith("chrome-cdp/")
              ? activeModel.split("/")[1] || "gemini"
              : "gemini"
            return handleLaunchCdp(
              activeCdpEngine,
              false,
              slotId || activeJob?.preferred_cdp_slot || 1
            )
          }}
          onRestartBrowser={(slotId) => {
            const activeModel =
              activeJob?.model || status?.settings?.default_model || ""
            const activeCdpEngine = activeModel.startsWith("chrome-cdp/")
              ? activeModel.split("/")[1] || "gemini"
              : "gemini"
            return handleLaunchCdp(
              activeCdpEngine,
              true,
              slotId || activeJob?.active_cdp_slot || activeJob?.preferred_cdp_slot || 1
            )
          }}
          onRetryMetadata={handleRetryMetadata}
          onDeleteGeneration={handleDeleteGeneration}
          onOpenFolder={handleOpenFolder}
          onBackToSetup={handleBackToSetup}
        />
      )}

      {activeTab === "gallery" && (
        <GalleryScreen
          jobs={jobs}
          activeJob={activeJob}
          picassyCategories={status?.picassy_categories || []}
          onSelectJob={(j) => selectJobAndRemember(j)}
          onNavigateTab={handleSelectTab}
          onUpdateJob={handleUpdateJob}
          onRegenerateAllMetadata={handleRegenerateAllMetadata}
          onMapJobTags={handleMapJobTags}
          onRemoveWatermarks={handleRemoveWatermarks}
          onUpdateMetadata={(genId, updates) =>
            handleUpdateGeneration(genId, updates)
          }
          onDeleteGeneration={handleDeleteGeneration}
          onBulkDeleteGenerations={handleBulkDeleteGenerations}
          onReconcileFolder={handleReconcileJobFolder}
          onRetryMetadata={handleRetryMetadata}
          onRetrySingleTurn={handleRetrySingleTurn}
          onOpenFolder={handleOpenFolder}
          onChangeJobFolder={async (jid) => {
            await handlePickExportFolder(jid)
          }}
          onDeleteJob={handleDeleteJob}
          onJobSynced={(updatedJob) => updateJobInState(updatedJob)}
        />
      )}

      {activeTab === "settings" && (
        <SettingsPanel
          settings={status?.settings || null}
          providers={status?.providers || []}
          cdp={status?.cdp || null}
          cdpSlots={status?.cdp_slots || []}
          pinterestCdp={status?.pinterest_cdp || null}
          picassyCategories={status?.picassy_categories || []}
          aspectRatios={status?.aspect_ratios || ["1:1", "4:5", "2:3", "9:16", "16:9", "3:2"]}
          metadataLanguages={
            status?.metadata_languages || ["English", "Vietnamese"]
          }
          onSaveSettings={handleSaveSettings}
          onPickExportFolder={() => handlePickExportFolder()}
          onLaunchCdp={handleLaunchCdp}
          onLaunchPinterestCdp={handleLaunchPinterestCdp}
          onResetWorkspace={handleResetWorkspace}
        />
      )}
    </StudioLayout>
  )
}

export default App
