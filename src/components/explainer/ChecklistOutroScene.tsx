import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { ArrowRight, Check } from "lucide-react";
import type { ChecklistOutroSceneProps } from "../../types";
import { ExplainerIcon } from "./ExplainerIcon";
import { ExplainerMascot } from "./ExplainerMascot";

export const ChecklistOutroScene: React.FC<ChecklistOutroSceneProps> = ({
  headline,
  items,
  cta_text,
  icon = "shield-check",
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const surface = style.surfaceColor || "#FFFFFF";
  const primary = style.primaryColor || "#2563EB";
  const secondary = style.secondaryColor || "#0EA5E9";
  const accent = style.accentColor || "#10B981";
  const textColor = style.textColor || "#0F172A";
  const fontFamily = style.fontFamily || "Inter, sans-serif";

  const headSpring = spring({ frame, fps, config: { damping: 14, stiffness: 120 } });
  const visibleItems = (items || []).slice(0, 4);
  const itemCount = Math.max(1, visibleItems.length);

  // Voiceover-paced timing across the full scene
  const safeDur = Math.max(120, durationInFrames);
  const activeSpan = safeDur * 0.68;
  const segLen = activeSpan / itemCount;

  const ctaDelay = Math.round(safeDur * 0.7);
  const ctaSpring = spring({
    frame: Math.max(0, frame - ctaDelay),
    fps,
    config: { damping: 12, stiffness: 115 },
  });

  const bubbleSpring = spring({
    frame: Math.max(0, frame - (ctaDelay + 8)),
    fps,
    config: { damping: 12, stiffness: 135 },
  });

  const wrapUpSpring = spring({
    frame: Math.max(0, frame - Math.round(safeDur * 0.76)),
    fps,
    config: { damping: 16, stiffness: 90 },
  });

  const getRowFocus = (idx: number) => {
    const winStart = 14 + idx * segLen;
    const winEnd = winStart + segLen;

    const enterFocus =
      idx === 0
        ? 1
        : spring({
            frame: Math.max(0, frame - Math.round(winStart)),
            fps,
            config: { damping: 15, stiffness: 105 },
          });

    const exitFocus =
      idx === itemCount - 1
        ? 0
        : spring({
            frame: Math.max(0, frame - Math.round(winEnd)),
            fps,
            config: { damping: 15, stiffness: 105 },
          });

    const baseFocus = Math.max(0, Math.min(1, enterFocus - exitFocus));
    return Math.min(1, baseFocus + wrapUpSpring * (1 - baseFocus));
  };

  const shimmerX = interpolate(frame % 85, [0, 85], [-220, 760]);
  const arrowNudge = Math.sin(frame / 10) * 5;
  const headerIconFloat = Math.sin(frame / 16) * 4;

  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "68px 140px 80px",
        fontFamily,
        overflow: "hidden",
      }}
    >
      {/* Header with Animated Icon */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 22,
          marginBottom: 44,
          transform: `translateY(${interpolate(headSpring, [0, 1], [28, 0])}px)`,
          opacity: headSpring,
        }}
      >
        <div
          style={{
            width: 76,
            height: 76,
            borderRadius: 22,
            backgroundColor: `${accent}18`,
            border: `2px solid ${accent}33`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            transform: `translateY(${headerIconFloat}px)`,
          }}
        >
          <ExplainerIcon name={icon} size={42} color={accent} strokeWidth={2.3} />
        </div>
        <h2
          style={{
            margin: 0,
            fontSize: 58,
            fontWeight: 800,
            letterSpacing: "-0.03em",
            color: textColor,
          }}
        >
          {headline}
        </h2>
      </div>

      {/* Voiceover-Synced Animated Checklist Rows */}
      <div
        style={{
          width: "100%",
          maxWidth: 1180,
          display: "flex",
          flexDirection: "column",
          gap: 22,
          marginBottom: cta_text ? 46 : 0,
        }}
      >
        {visibleItems.map((rule, idx) => {
          const rowDelay = Math.round(12 + idx * (segLen * 0.75));
          const rowSpring = spring({
            frame: Math.max(0, frame - rowDelay),
            fps,
            config: { damping: 14, stiffness: 115 },
          });
          const checkPop = spring({
            frame: Math.max(0, frame - (rowDelay + 6)),
            fps,
            config: { damping: 10, stiffness: 180 },
          });

          const focus = getRowFocus(idx);
          const rowOpacity = rowSpring * interpolate(focus, [0, 1], [0.76, 1]);
          const rowScale = interpolate(focus, [0, 1], [0.985, 1.02]);

          return (
            <div
              key={idx}
              style={{
                backgroundColor: surface,
                borderRadius: 24,
                padding: "28px 38px",
                position: "relative",
                overflow: "hidden",
                display: "flex",
                alignItems: "center",
                gap: 26,
                boxShadow:
                  focus > 0.6
                    ? `0 22px 50px ${accent}20, 0 6px 16px rgba(15, 23, 42, 0.06)`
                    : "0 14px 36px rgba(15, 23, 42, 0.05), 0 4px 10px rgba(15, 23, 42, 0.03)",
                border: `2px solid ${focus > 0.6 ? `${accent}55` : "rgba(15, 23, 42, 0.07)"}`,
                transform: `translateX(${interpolate(rowSpring, [0, 1], [-48, 0])}px) scale(${rowScale})`,
                opacity: rowOpacity,
              }}
            >
              {/* Left Accent Indicator Bar */}
              <div
                style={{
                  position: "absolute",
                  top: 0,
                  bottom: 0,
                  left: 0,
                  width: 8,
                  backgroundColor: accent,
                  opacity: interpolate(focus, [0, 1], [0.25, 1]),
                }}
              />

              <div
                style={{
                  width: 56,
                  height: 56,
                  borderRadius: "50%",
                  backgroundColor: accent,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                  boxShadow: `0 10px 22px ${accent}40`,
                  transform: `scale(${checkPop * interpolate(focus, [0, 1], [0.95, 1.06])})`,
                }}
              >
                <Check size={30} color="#FFFFFF" strokeWidth={3.2} />
              </div>

              <div
                style={{
                  fontSize: 33,
                  fontWeight: 600,
                  color: textColor,
                  lineHeight: 1.3,
                }}
              >
                {rule}
              </div>
            </div>
          );
        })}
      </div>

      {/* Bottom Branded CTA Pill with Shimmer */}
      {cta_text && (
        <div
          style={{
            position: "relative",
            overflow: "hidden",
            display: "inline-flex",
            alignItems: "center",
            gap: 18,
            padding: "22px 44px",
            borderRadius: 999,
            background: `linear-gradient(135deg, ${primary}, ${secondary})`,
            color: "#FFFFFF",
            fontSize: 29,
            fontWeight: 700,
            boxShadow: `0 20px 44px ${primary}3D`,
            transform: `translateY(${interpolate(ctaSpring, [0, 1], [28, 0])}px) scale(${interpolate(
              ctaSpring,
              [0, 1],
              [0.92, 1]
            )})`,
            opacity: ctaSpring,
          }}
        >
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              width: 110,
              background: "linear-gradient(90deg, transparent, rgba(255,255,255,0.28), transparent)",
              transform: `translateX(${shimmerX}px) skewX(-20deg)`,
              pointerEvents: "none",
            }}
          />
          <span>{cta_text}</span>
          <div style={{ display: "flex", transform: `translateX(${arrowNudge}px)` }}>
            <ArrowRight size={30} color="#FFFFFF" strokeWidth={2.8} />
          </div>
        </div>
      )}

      {/* Friendly 2D Cartoon Mascot Giving Thumbs-Up (Bottom-Right) */}
      <div
        style={{
          position: "absolute",
          bottom: 24,
          right: 58,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
        }}
      >
        <div
          style={{
            marginBottom: 6,
            padding: "8px 18px",
            borderRadius: 18,
            backgroundColor: surface,
            border: `1.5px solid ${accent}40`,
            boxShadow: "0 10px 24px rgba(15, 23, 42, 0.09)",
            color: accent,
            fontSize: 20,
            fontWeight: 800,
            transform: `translateY(${interpolate(bubbleSpring, [0, 1], [14, 0])}px) scale(${bubbleSpring})`,
            opacity: bubbleSpring,
          }}
        >
          All Set!
        </div>
        <ExplainerMascot
          pose="thumbs_up"
          primaryColor={primary}
          secondaryColor={secondary}
          accentColor={accent}
          size={205}
        />
      </div>
    </AbsoluteFill>
  );
};