# Функції для генерації PDF-звітів про ігри та статистику гравців, включаючи ASCII-транслитерацію кирилиці для сумісності з шрифтом Helvetica.
from __future__ import annotations

from typing import Any

# Simple ASCII transliteration helper so zero-dependency PDF renders cleanly with standard Helvetica font
_CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ye",
    "ж": "zh", "з": "z", "и": "y", "і": "i", "ї": "yi", "й": "y", "к": "k", "л": "l",
    "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ь": "", "ю": "yu", "я": "ya",
    "А": "A", "Б": "B", "В": "V", "Г": "H", "Ґ": "G", "Д": "D", "Е": "E", "Є": "Ye",
    "Ж": "Zh", "З": "Z", "И": "Y", "І": "I", "Ї": "Yi", "Й": "Y", "К": "K", "Л": "L",
    "М": "M", "Н": "N", "О": "O", "П": "P", "Р": "R", "С": "S", "Т": "T", "У": "U",
    "Ф": "F", "Х": "Kh", "Ц": "Ts", "Ч": "Ch", "Ш": "Sh", "Щ": "Shch", "Ь": "", "Ю": "Yu", "Я": "Ya",
    "ʼ": "'", "’": "'", "—": "-", "–": "-",
}


def _pdf_safe(text: str) -> str:
    out = "".join(_CYR_TO_LAT.get(ch, ch) for ch in str(text))
    out = out.encode("latin-1", errors="replace").decode("latin-1")
    return out.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_single_page_pdf(commands: list[str]) -> bytes:
    stream_data = "\n".join(commands).encode("latin-1", errors="replace")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n",
        f"6 0 obj\n<< /Length {len(stream_data)} >>\nstream\n".encode("ascii") + stream_data + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def generate_game_pdf(game: dict[str, Any], analysis: dict[str, Any] | None) -> bytes:
    cmds: list[str] = []
    cmds.append("BT /F2 18 Tf 48 790 Td (ChessMind 3D - Game Report) Tj ET")
    cmds.append(
        f"BT /F1 10 Tf 48 768 Td (Game ID: {_pdf_safe(game['game_id'])} | Player: {_pdf_safe(game['username'])} | Level: {_pdf_safe(game['level'])}) Tj ET"
    )
    cmds.append(
        f"BT /F1 10 Tf 48 752 Td (Status: {_pdf_safe(game['status'])} | Winner: {_pdf_safe(str(game.get('winner') or '-'))} | Moves: {len(game.get('moves', []))}) Tj ET"
    )

    # Vector eval curve box
    cmds.append("0.85 0.85 0.85 RG 1 w 48 610 499 120 re S")
    cmds.append("0.6 0.6 0.6 RG 0.5 w 48 670 m 547 670 l S")
    moves = game.get("moves") or []
    eval_points = [float(m["eval_cp"]) for m in moves if m.get("eval_cp") is not None]
    if len(eval_points) >= 2:
        cmds.append("0.83 0.64 0.35 RG 1.5 w")
        for idx, cp in enumerate(eval_points):
            x = 52 + (idx / max(1, len(eval_points) - 1)) * 490
            clamped = max(-1000.0, min(1000.0, cp))
            y = 670 + (clamped / 1000.0) * 52
            cmds.append(f"{x:.1f} {y:.1f} {'m' if idx == 0 else 'l'}")
        cmds.append("S")

    y_pos = 585
    if analysis and analysis.get("result"):
        res = analysis["result"]
        cmds.append(
            f"BT /F2 11 Tf 48 {y_pos} Td (Summary: {_pdf_safe(res.get('summary', ''))[:95]}) Tj ET"
        )
        y_pos -= 20
        for mk in (res.get("mistakes") or [])[:16]:
            line = f"Ply {mk.get('ply')}: {mk.get('move')} [{mk.get('severity')}] - alt: {mk.get('best_alternative') or '-'} ({mk.get('cp_loss', 0)} cp)"
            cmds.append(f"BT /F1 9 Tf 48 {y_pos} Td ({_pdf_safe(line)[:100]}) Tj ET")
            y_pos -= 14
            if y_pos < 60:
                break
    else:
        cmds.append(f"BT /F1 10 Tf 48 {y_pos} Td (Post-game analysis pending or unavailable.) Tj ET")

    return _build_single_page_pdf(cmds)


def generate_player_stats_pdf(user: dict[str, Any], dashboard: dict[str, Any]) -> bytes:
    cmds: list[str] = [
        "BT /F2 18 Tf 48 790 Td (ChessMind 3D - Player Performance Report) Tj ET",
        f"BT /F1 11 Tf 48 764 Td (Player: {_pdf_safe(user['username'])} | Email: {_pdf_safe(user['email'])}) Tj ET",
        f"BT /F1 11 Tf 48 746 Td (Adaptive ELO: {dashboard.get('adaptive_elo', 1200)} | Period: {_pdf_safe(dashboard.get('period', 'all'))}) Tj ET",
        f"BT /F1 11 Tf 48 728 Td (Games: {dashboard.get('games_played', 0)} | Wins: {dashboard.get('wins', 0)} | Losses: {dashboard.get('losses', 0)} | Draws: {dashboard.get('draws', 0)}) Tj ET",
        f"BT /F1 11 Tf 48 710 Td (Win Rate: {dashboard.get('win_rate_pct', 0)}% | Avg Accuracy: {dashboard.get('avg_accuracy_pct', 0)}%) Tj ET",
        "BT /F2 12 Tf 48 675 Td (Mistake Patterns:) Tj ET",
    ]
    y = 655
    for k, v in (dashboard.get("mistake_patterns") or {}).items():
        cmds.append(f"BT /F1 10 Tf 56 {y} Td ({_pdf_safe(k)}: {v}) Tj ET")
        y -= 16
    return _build_single_page_pdf(cmds)
