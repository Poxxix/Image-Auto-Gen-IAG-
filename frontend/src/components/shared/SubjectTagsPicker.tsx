import * as React from "react"
import { Tag, X, Plus } from "@phosphor-icons/react"
import {
  searchTaxonomyTags,
  type TaxonomyTagHit,
} from "@/services/studioApi"
import { cn } from "@/lib/utils"

const DOMAIN_BADGE_LABELS: Record<string, string> = {
  nail: "Nail",
  living_room: "Living Room",
  tattoo: "Tattoo",
  fashion: "Fashion",
  portrait_model: "Portrait/Model",
  car_vehicle: "Car",
  art_drawing: "Art",
  flower: "Flower",
  nature_landscape: "Nature",
  animal: "Animal",
  anime_popculture: "Anime/Pop",
  other_hard: "Subject",
  soft_universal: "Soft",
}

export interface SubjectTagsPickerProps {
  value: string[]
  onChange: (next: string[]) => void
  domain?: string
  placeholder?: string
  compact?: boolean
}

export function SubjectTagsPicker({
  value,
  onChange,
  domain = "auto",
  placeholder = "Thêm tag chủ thể cố định",
  compact = false,
}: SubjectTagsPickerProps) {
  const [query, setQuery] = React.useState("")
  const [hits, setHits] = React.useState<TaxonomyTagHit[]>([])
  const [open, setOpen] = React.useState(false)
  const containerRef = React.useRef<HTMLDivElement | null>(null)

  React.useEffect(() => {
    const onDocClick = (ev: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(ev.target as Node)
      ) {
        setOpen(false)
      }
    }
    document.addEventListener("mousedown", onDocClick)
    return () => document.removeEventListener("mousedown", onDocClick)
  }, [])

  React.useEffect(() => {
    if (!open && !query.trim()) return
    const timer = window.setTimeout(() => {
      const effDomain =
        domain && domain !== "auto" && domain !== "soft_universal"
          ? domain
          : "all"
      searchTaxonomyTags(query.trim(), effDomain, "all", 18)
        .then((res) => {
          const existing = new Set(value.map((v) => v.toLowerCase()))
          setHits(res.filter((h) => !existing.has(h.tag.toLowerCase())))
        })
        .catch(() => setHits([]))
    }, 140)
    return () => window.clearTimeout(timer)
  }, [query, domain, open, value])

  const addTag = (rawTag: string) => {
    const clean = rawTag.replace(/\s+/g, " ").trim()
    if (!clean) return
    if (value.some((v) => v.toLowerCase() === clean.toLowerCase())) {
      setQuery("")
      return
    }
    onChange([...value, clean])
    setQuery("")
  }

  const removeTag = (tagToRemove: string) => {
    onChange(value.filter((t) => t !== tagToRemove))
  }

  return (
    <div ref={containerRef} className="relative flex flex-col gap-1.5">
      {value.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {value.map((tag) => (
            <span
              key={tag}
              className="inline-flex items-center gap-1 rounded border border-[#383838] bg-[#262626] px-2 py-0.5 text-[11px] font-medium text-[#F5F5F5]"
            >
              <Tag size={10} className="text-[#A3A3A3]" />
              {tag}
              <button
                type="button"
                onClick={() => removeTag(tag)}
                title={`Remove ${tag}`}
                className="rounded p-0.5 text-[#A3A3A3] hover:bg-[#EF4444]/15 hover:text-[#FCA5A5] cursor-pointer"
              >
                <X size={10} />
              </button>
            </span>
          ))}
        </div>
      )}

      <div className="flex items-center gap-1.5">
        <input
          type="text"
          value={query}
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            setQuery(e.target.value)
            setOpen(true)
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault()
              if (hits.length > 0 && query.trim()) {
                const exact = hits.find(
                  (h) => h.tag.toLowerCase() === query.trim().toLowerCase()
                )
                addTag(exact ? exact.tag : query)
              } else {
                addTag(query)
              }
            } else if (e.key === "Escape") {
              setOpen(false)
            }
          }}
          placeholder={placeholder}
          className={cn(
            "w-full rounded-md border border-[#2E2E2E] bg-[#262626] px-2.5 text-[#F5F5F5] placeholder:text-[#737373] outline-none focus:border-[#A3A3A3]",
            compact ? "h-8 text-xs" : "h-9 text-xs sm:text-sm"
          )}
        />
        {query.trim() && (
          <button
            type="button"
            onClick={() => addTag(query)}
            className={cn(
              "inline-flex shrink-0 items-center gap-1 rounded-md border border-[#383838] bg-[#262626] px-2.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer",
              compact ? "h-8" : "h-9"
            )}
          >
            <Plus size={12} /> Add
          </button>
        )}
      </div>

      {open && hits.length > 0 && (
        <div className="absolute top-full left-0 right-0 z-30 mt-1 max-h-52 overflow-y-auto rounded-md border border-[#383838] bg-[#1C1C1C] py-1 shadow-xl">
          {hits.map((hit) => (
            <button
              key={`${hit.domain}-${hit.tag}`}
              type="button"
              onMouseDown={(e) => {
                e.preventDefault()
                addTag(hit.tag)
              }}
              className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs text-[#F5F5F5] hover:bg-[#2A2A2A] cursor-pointer"
            >
              <span className="truncate">{hit.tag}</span>
              <span
                className={cn(
                  "shrink-0 rounded px-1.5 py-0.5 font-mono-tech text-[10px]",
                  hit.is_soft
                    ? "bg-[#262626] text-[#A3A3A3]"
                    : "bg-[#2E2E2E] text-[#FAFAFA]"
                )}
              >
                {DOMAIN_BADGE_LABELS[hit.domain] || hit.domain}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
