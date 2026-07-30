// 字幕条：用户临时/最终字幕 + AI 字幕（§2.1）

interface SubtitlesProps {
  userPartial: string;
  userFinal: string;
  assistant: string;
}

export function Subtitles({ userPartial, userFinal, assistant }: SubtitlesProps) {
  return (
    <div className="subtitles">
      {assistant && <div className="subtitle assistant">{assistant}</div>}
      {(userPartial || userFinal) && (
        <div className="subtitle user">{userPartial || userFinal}</div>
      )}
      <style>{`
        .subtitles { position: absolute; left: 0; right: 0; bottom: 12%; display: flex; flex-direction: column; align-items: center; gap: 8px; pointer-events: none; padding: 0 16px; }
        .subtitle { max-width: 80%; padding: 8px 14px; border-radius: 14px; font-size: 15px; line-height: 1.5; backdrop-filter: blur(6px); }
        .subtitle.assistant { background: rgba(30, 22, 44, 0.72); color: #f3eefc; }
        .subtitle.user { background: rgba(64, 52, 90, 0.6); color: #cfc6e3; font-style: italic; }
      `}</style>
    </div>
  );
}
