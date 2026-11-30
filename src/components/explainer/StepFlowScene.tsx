import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { StepFlowSceneProps } from "../../types";
import { ExplainerIcon } from "./ExplainerIcon";
import { ExplainerMascot } from "./ExplainerMascot";

export const StepFlowScene: React.FC<StepFlowSceneProps> = ({
  headline,
  steps,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const surface = style.surfaceColor || "#FFFFFF";
  const primary = style.primaryColor || "#2563EB";
  const secondary = style.secondaryColor || "#0EA5E9";
  const accent = style.accentColor || "#10B981";
  const textColor = style.textColor || "#0F172A";
  const subtextColor = style.subtextColor || "#475569";
  const fontFamily = style.fontFamily || "Inter, sans-serif";

  const headSpring = spring({ frame, fps, config: { damping: 14, stiffness: 120 } });
  const visibleSteps = (steps || []).slice(0, 3);
  const stepCount = Math.max(1, visibleSteps.length);
  const stepColors = [primary, secondary, accent];

  // Voiceover-paced spotlight windows across the full scene duration
  const safeDur = Math.max(120, durationInFrames);
  const activeSpan = safeDur * 0.86;
  const wrapUpStart = Math.round(safeDur * 0.86);
  const wrapUpSpring = spring({
    frame: Math.max(0, frame - wrapUpStart),
    fps,
    config: { damping: 16, stiffness: 90 },
  });

  const getStepFocus = (idx: number) => {
    const segLen = activeSpan / stepCount;
    const winStart = idx * segLen;
    const winEnd = (idx + 1) * segLen;

    const enterFocus =
      idx === 0
        ? 1
        : spring({
            frame: Math.max(0, frame - Math.round(winStart)),
            fps,
            config: { damping: 15, stiffness: 100 },
          });

    const exitFocus =
      idx === stepCount - 1
        ? 0
        : spring({
            frame: Math.max(0, frame - Math.round(winEnd)),
            fps,
            config: { damping: 15, stiffness: 100 },
          });

    const baseFocus = Math.max(0, Math.min(1, enterFocus - exitFocus));
    return Math.min(1, baseFocus + wrapUpSpring * (1 - baseFocus));
  };

  const renderAnimatedArrow = (idx: number, color: string) => {
    const segLen = activeSpan / stepCount;
    const drawStart = Math.max(24, Math.round((idx + 1) * segLen - 18));
    const progress = interpolate(frame, [drawStart, drawStart + 20], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const dashOffset = interpolate(progress, [0, 1], [86, 0]);
    const headOpacity = interpolate(progress, [0.65, 1], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    // Traveling pulse dot once arrow is drawn
    const dotPhase = ((frame - drawStart) % 45) / 45;
    const dotX = interpolate(dotPhase, [0, 1], [8, 70]);
    const dotOpacity = progress >= 0.99 ? interpolate(dotPhase, [0, 0.15, 0.85, 1], [0, 1, 1, 0]) : 0;

    return (
      <div
        style={{
          width: 88,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          flexShrink: 0,
        }}
      >
        <svg width="84" height="44" viewBox="0 0 88 44" fill="none">
          {/* Subtle guide track */}
          <line
            x1="4"
            y1="22"
            x2="72"
            y2="22"
            stroke={`${color}26`}
            strokeWidth="5"
            strokeLinecap="round"
            strokeDasharray="6 8"
          />
          {/* Animated active arrow */}
          <line
            x1="4"
            y1="22"
            x2="72"
            y2="22"
            stroke={color}
            strokeWidth="5"
            strokeLinecap="round"
            strokeDasharray="86"
            strokeDashoffset={dashOffset}
          />
          <polyline
            points="58,9 76,22 58,35"
            stroke={color}
            strokeWidth="5"
            strokeLinecap="round"
            strokeLinejoin="round"
            opacity={headOpacity}
          />
          <circle cx={dotX} cy="22" r="5" fill={color} opacity={dotOpacity} />
        </svg>
      </div>
    );
  };

  const overallProgress = interpolate(frame, [10, Math.max(20, safeDur - 15)], [0, 100], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill
      style={{
        display: "flex",
        flexDirection: "column",
        justifyContent: "flex-start",
        alignItems: "center",
        padding: "78px 92px 210px",
        fontFamily,
        overflow: "hidden",
      }}
    >
      {/* Headline */}
      <h2
        style={{
          margin: "0 0 54px 0",
          fontSize: 58,
          fontWeight: 800,
          letterSpacing: "-0.03em",
          color: textColor,
          textAlign: "center",
          transform: `translateY(${interpolate(headSpring, [0, 1], [28, 0])}px)`,
          opacity: headSpring,
        }}
      >
        {headline}
      </h2>

      {/* 3-Step Flow Row */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          width: "100%",
        }}
      >
        {visibleSteps.map((item, idx) => {
          const cardDelay = 12 + idx * 20;
          const cardSpring = spring({
            frame: Math.max(0, frame - cardDelay),
            fps,
            config: { damping: 13, stiffness: 115 },
          });
          const focus = getStepFocus(idx);
          const stepColor = stepColors[idx % stepColors.length];
          const stepNumber = item.step ?? idx + 1;

          const cardOpacity = cardSpring * interpolate(focus, [0, 1], [0.72, 1]);
          const focusScale = interpolate(focus, [0, 1], [0.96, 1.035]);
          const enterScale = interpolate(cardSpring, [0, 1], [0.92, 1]);
          const iconFloat = Math.sin(frame / 14 + idx * 1.4) * (2 + focus * 4);

          return (
            <React.Fragment key={stepNumber}>
              <div
                style={{
                  flex: 1,
                  maxWidth: 480,
                  minHeight: 410,
                  backgroundColor: surface,
                  borderRadius: 30,
                  padding: "42px 34px",
                  position: "relative",
                  overflow: "hidden",
                  boxShadow:
                    focus > 0.6
                      ? `0 28px 62px ${stepColor}26, 0 6px 18px rgba(15, 23, 42, 0.08)`
                      : "0 18px 42px rgba(15, 23, 42, 0.05), 0 4px 12px rgba(15, 23, 42, 0.03)",
                  border: `2px solid ${stepColor}${focus > 0.6 ? "58" : "20"}`,
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  textAlign: "center",
                  transform: `translateY(${
                    interpolate(cardSpring, [0, 1], [44, 0]) - focus * 8
                  }px) scale(${enterScale * focusScale})`,
                  opacity: cardOpacity,
                }}
              >
                {/* Active Top Strip */}
                <div
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    right: 0,
                    height: 8,
                    backgroundColor: stepColor,
                    opacity: interpolate(focus, [0, 1], [0.25, 1]),
                  }}
                />

                {/* Step Number Pill */}
                <div
                  style={{
                    padding: "8px 20px",
                    borderRadius: 999,
                    backgroundColor: focus > 0.6 ? stepColor : `${stepColor}18`,
                    color: focus > 0.6 ? "#FFFFFF" : stepColor,
                    fontSize: 20,
                    fontWeight: 800,
                    letterSpacing: "0.1em",
                    marginBottom: 26,
                  }}
                >
                  STEP 0{stepNumber}
                </div>

                {/* Animated Icon Container */}
                <div
                  style={{
                    width: 108,
                    height: 108,
                    borderRadius: "50%",
                    backgroundColor: `${stepColor}14`,
                    border: `2.5px solid ${stepColor}${focus > 0.6 ? "66" : "2E"}`,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    marginBottom: 24,
                    transform: `translateY(${iconFloat}px) scale(${interpolate(focus, [0, 1], [0.94, 1.06])})`,
                  }}
                >
                  <ExplainerIcon name={item.icon} size={52} color={stepColor} strokeWidth={2.2} />
                </div>

                {/* Step Title */}
                <div
                  style={{
                    fontSize: 36,
                    fontWeight: 800,
                    letterSpacing: "-0.02em",
                    color: textColor,
                    marginBottom: 14,
                    lineHeight: 1.15,
                  }}
                >
                  {item.title}
                </div>

                {/* Step Subtext */}
                <p
                  style={{
                    margin: 0,
                    fontSize: 24,
                    fontWeight: 500,
                    color: subtextColor,
                    lineHeight: 1.38,
                  }}
                >
                  {item.subtext}
                </p>
              </div>

              {idx < visibleSteps.length - 1 && renderAnimatedArrow(idx, stepColor)}
            </React.Fragment>
          );
        })}
      </div>

      {/* Subtle Bottom Progress Pill (Bottom-Left) */}
      <div
        style={{
          position: "absolute",
          bottom: 58,
          left: 96,
          display: "flex",
          alignItems: "center",
          gap: 18,
          padding: "14px 26px",
          borderRadius: 999,
          backgroundColor: `${surface}EC`,
          border: `1.5px solid ${primary}22`,
          boxShadow: "0 12px 30px rgba(15, 23, 42, 0.06)",
        }}
      >
        <span
          style={{
            fontSize: 20,
            fontWeight: 800,
            color: primary,
            letterSpacing: "0.06em",
            textTransform: "uppercase",
          }}
        >
          Quick Process
        </span>
        <div
          style={{
            width: 240,
            height: 10,
            borderRadius: 999,
            backgroundColor: `${primary}1A`,
            overflow: "hidden",
          }}
        >
          <div
            style={{
              width: `${overallProgress}%`,
              height: "100%",
              borderRadius: 999,
              background: `linear-gradient(90deg, ${primary}, ${secondary}, ${accent})`,
            }}
          />
        </div>
      </div>

      {/* Friendly 2D Cartoon Mascot with Laptop (Bottom-Right) */}
      <div
        style={{
          position: "absolute",
          bottom: 22,
          right: 76,
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "center",
        }}
      >
        <ExplainerMascot
          pose="laptop"
          primaryColor={primary}
          secondaryColor={secondary}
          accentColor={accent}
          size={195}
        />
      </div>
    </AbsoluteFill>
  );
};