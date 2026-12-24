import * as React from "react"
import { Switch } from "@/components/ui/switch"
import {
  REVERSE_DNA_FIELD_LABELS,
  REVERSE_PROMPT_PRESETS_FALLBACK,
  type ReverseMutationLevel,
  type ReversePromptConfig,
  type ReversePromptEngine,
} from "@/services/studioApi"
import { cn } from "@/lib/utils"

export interface ReversePromptPanelProps {
  value: ReversePromptConfig
  onChange: (next: ReversePromptConfig) => void
  compact?: boolean
}

const MUTATION_OPTIONS: Array<{ id: ReverseMutationLevel; label: string }> = [
  { id: "lock", label: "Lock" },
  { id: "shift", label: "Shift" },
  { id: "wild", label: "Wild" },
]

const ENGINE_OPTIONS: Array<{ id: ReversePromptEngine; label: string }> = [
  { id: "muse_cdp", label: "Muse CDP (ưu tiên)" },
  { id: "vision_api", label: "Vision API" },
  { id: "muse_only", label: "Muse Only" },
]

export function ReversePromptPanel({
  value,
  onChange,
  compact = false,
}: ReversePromptPanelProps) {
  const applyPreset = (presetId: string) => {
    const found = REVERSE_PROMPT_PRESETS_FALLBACK.find((p) => p.id === presetId)
    if (!found) return
    onChange({
      ...value,
      preset: found.id,
      mutation_levels: { ...found.mutation_levels },
    })
  }

  return (
    <div
      className={cn(
        "flex flex-col gap-3 rounded-md border border-[#2E2E2E] bg-[#171717]",
        compact ? "p-3" : "p-3.5"
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-xs font-semibold text-[#F5F5F5]">
            Cấu hình biến đổi DNA (Ref → Prompt)
          </p>
          <p className="text-[11px] text-[#737373]">
            Đọc ảnh mẫu → bóc tách 7 lớp Vibe-First DNA → giữ đúng chất ảnh/màu/thập niên rồi vẽ thuần prompt.
          </p>
        </div>
        <div className="inline-flex flex-wrap items-center rounded-md border border-[#2E2E2E] bg-[#121212] p-0.5">
          {ENGINE_OPTIONS.map((eng) => {
            const active = value.engine === eng.id
            return (
              <button
                key={eng.id}
                type="button"
                onClick={() => onChange({ ...value, engine: eng.id })}
                className={cn(
                  "rounded px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                  active
                    ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                    : "text-[#A3A3A3] hover:text-[#F5F5F5]"
                )}
              >
                {eng.label}
              </button>
            )
          })}
        </div>
      </div>

      {/* Quick Presets */}
      <div className="flex flex-wrap gap-1.5">
        {REVERSE_PROMPT_PRESETS_FALLBACK.map((preset) => {
          const active = value.preset === preset.id
          return (
            <button
              key={preset.id}
              type="button"
              title={preset.description}
              onClick={() => applyPreset(preset.id)}
              className={cn(
                "rounded border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                active
                  ? "border-[#D4D4D4] bg-[#262626] text-[#F5F5F5]"
                  : "border-[#2E2E2E] bg-[#121212] text-[#A3A3A3] hover:border-[#404040] hover:text-[#F5F5F5]"
              )}
            >
              {preset.label}
            </button>
          )
        })}
      </div>

      {/* 7 Variable Lock / Shift / Wild Controls */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {REVERSE_DNA_FIELD_LABELS.map((field) => {
          const current = value.mutation_levels[field.id] || "shift"
          return (
            <div
              key={field.id}
              className="flex items-center justify-between gap-2 rounded border border-[#262626] bg-[#121212] px-2.5 py-1.5"
            >
              <span className="truncate text-[11px] font-medium text-[#D4D4D4]">
                {field.label}
              </span>
              <div className="inline-flex shrink-0 rounded border border-[#2E2E2E] bg-[#1C1C1C] p-0.5">
                {MUTATION_OPTIONS.map((opt) => {
                  const isSel = current === opt.id
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() =>
                        onChange({
                          ...value,
                          preset: "custom",
                          mutation_levels: {
                            ...value.mutation_levels,
                            [field.id]: opt.id,
                          },
                        })
                      }
                      className={cn(
                        "rounded px-1.5 py-0.5 text-[10px] font-medium transition-colors cursor-pointer",
                        isSel
                          ? opt.id === "wild"
                            ? "bg-[#FAFAFA] text-[#121212] font-semibold"
                            : opt.id === "shift"
                              ? "bg-[#404040] text-[#F5F5F5] font-semibold"
                              : "bg-[#262626] text-[#F5F5F5] border border-[#525252]"
                          : "text-[#737373] hover:text-[#D4D4D4]"
                      )}
                    >
                      {opt.label}
                    </button>
                  )
                })}
              </div>
            </div>
          )
        })}
      </div>

      {/* Orientation Lock + Optional Variation Axes Mix Toggle + Extra Instruction */}
      <div className="flex flex-col gap-2.5 border-t border-[#262626] pt-2.5 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-4">
          <label className="inline-flex items-center gap-2 text-xs text-[#D4D4D4] cursor-pointer">
            <Switch
              checked={value.match_ref_orientation !== false}
              onCheckedChange={(checked) =>
                onChange({ ...value, match_ref_orientation: checked })
              }
            />
            <span>Match Ref Orientation (bám khung ảnh mẫu)</span>
          </label>
          <label className="inline-flex items-center gap-2 text-xs text-[#D4D4D4] cursor-pointer">
            <Switch
              checked={Boolean(value.mix_variation_axes)}
              onCheckedChange={(checked) =>
                onChange({ ...value, mix_variation_axes: checked })
              }
            />
            <span>Trộn thêm Variation Axes (tùy chọn)</span>
          </label>
        </div>
        <input
          type="text"
          value={value.extra_instruction || ""}
          onChange={(e) =>
            onChange({ ...value, extra_instruction: e.target.value })
          }
          placeholder="Ghi chú thêm cho prompt sinh ra"
          className="h-8 flex-1 rounded border border-[#2E2E2E] bg-[#121212] px-2.5 text-xs text-[#F5F5F5] placeholder:text-[#737373] outline-none sm:max-w-sm focus:border-[#525252]"
        />
      </div>
    </div>
  )
}
