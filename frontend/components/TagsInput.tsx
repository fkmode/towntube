"use client";

import { useRef, useState, type KeyboardEvent } from "react";

export const MAX_TAGS = 30;

function cleanTag(raw: string): string {
  return raw.trim().replace(/^#+/, "").trim();
}

export function tagsTotalLength(tags: string[]): number {
  if (tags.length === 0) return 0;
  return tags.reduce((sum, t) => sum + t.length, 0) + (tags.length - 1);
}

interface TagsInputProps {
  tags: string[];
  onChange: (tags: string[]) => void;
  disabled?: boolean;
  placeholder?: string;
}

export function TagsInput({ tags, onChange, disabled, placeholder }: TagsInputProps) {
  const [input, setInput] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  function addFromInput(raw: string) {
    const pieces = raw.split(",");
    const next = [...tags];
    for (const piece of pieces) {
      const tag = cleanTag(piece);
      if (!tag) continue;
      if (next.length >= MAX_TAGS) break;
      if (tag.includes("<") || tag.includes(">")) continue;
      if (next.some((t) => t.toLowerCase() === tag.toLowerCase())) continue;
      next.push(tag);
    }
    onChange(next);
    setInput("");
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      if (input.trim()) addFromInput(input);
    } else if (e.key === "Backspace" && !input && tags.length > 0) {
      onChange(tags.slice(0, -1));
    }
  }

  return (
    <div
      className="tags-box"
      onClick={() => inputRef.current?.focus()}
      aria-disabled={disabled}
      style={disabled ? { opacity: 0.6, cursor: "not-allowed" } : undefined}
    >
      {tags.map((tag) => (
        <span key={tag} className="tag-chip">
          {tag}
          {!disabled ? (
            <button
              type="button"
              aria-label={`Retirer le tag ${tag}`}
              onClick={(e) => {
                e.stopPropagation();
                onChange(tags.filter((t) => t !== tag));
              }}
            >
              ×
            </button>
          ) : null}
        </span>
      ))}
      <input
        ref={inputRef}
        value={input}
        disabled={disabled}
        onChange={(e) => {
          const value = e.target.value;
          if (value.includes(",")) {
            addFromInput(value);
          } else {
            setInput(value);
          }
        }}
        onKeyDown={onKeyDown}
        onBlur={() => {
          if (input.trim()) addFromInput(input);
        }}
        placeholder={tags.length === 0 ? placeholder || "robots, histoire, short… (Entrée ou virgule pour ajouter)" : ""}
        aria-label="Ajouter un tag"
      />
    </div>
  );
}
