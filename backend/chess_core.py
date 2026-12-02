# Функції для управління шаховою логікою, включаючи представлення дошки, генерацію ходів, перевірку шахів та матів, а також оцінку матеріалу.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

FILES = "abcdefgh"
RANKS = "12345678"

PIECE_VALUES = {"p": 100, "n": 320, "b": 330, "r": 500, "q": 900, "k": 20000}


def sq_to_rc(sq: str) -> tuple[int, int]:
    f = FILES.index(sq[0])
    r = RANKS.index(sq[1])
    return 7 - r, f


def rc_to_sq(row: int, col: int) -> str:
    return f"{FILES[col]}{RANKS[7 - row]}"


def is_white_piece(p: str) -> bool:
    return p.isupper()


def piece_color(p: str) -> str:
    return "w" if p.isupper() else "b"


@dataclass
class LegalMove:
    uci: str
    from_sq: str
    to_sq: str
    piece: str
    captured: str | None
    promotion: str | None
    is_castling: bool = False
    is_en_passant: bool = False


class ChessBoard:
    def __init__(self, fen: str = START_FEN) -> None:
        self.grid: list[list[str | None]] = [[None] * 8 for _ in range(8)]
        self.turn: str = "w"
        self.castling: str = "KQkq"
        self.ep_square: str | None = None
        self.halfmove: int = 0
        self.fullmove: int = 1
        self.position_counts: dict[str, int] = {}
        self.load_fen(fen)

    def load_fen(self, fen: str) -> None:
        parts = fen.strip().split()
        if len(parts) < 4:
            raise ValueError("Invalid FEN string")
        rows = parts[0].split("/")
        if len(rows) != 8:
            raise ValueError("Invalid FEN board ranks")

        grid: list[list[str | None]] = [[None] * 8 for _ in range(8)]
        for r_idx, row_str in enumerate(rows):
            c_idx = 0
            for ch in row_str:
                if ch.isdigit():
                    c_idx += int(ch)
                elif ch in "pnbrqkPNBRQK":
                    if c_idx >= 8:
                        raise ValueError("FEN rank overflow")
                    grid[r_idx][c_idx] = ch
                    c_idx += 1
                else:
                    raise ValueError(f"Invalid FEN char: {ch}")
            if c_idx != 8:
                raise ValueError("Invalid FEN rank length")

        turn = parts[1]
        if turn not in ("w", "b"):
            raise ValueError("Invalid FEN turn")
        castling = parts[2]
        if castling != "-":
            for ch in castling:
                if ch not in "KQkq":
                    raise ValueError("Invalid FEN castling")
        ep = None if parts[3] == "-" else parts[3]
        if ep is not None and (len(ep) != 2 or ep[0] not in FILES or ep[1] not in RANKS):
            raise ValueError("Invalid FEN en-passant square")

        halfmove = int(parts[4]) if len(parts) > 4 else 0
        fullmove = int(parts[5]) if len(parts) > 5 else 1

        self.grid = grid
        self.turn = turn
        self.castling = castling
        self.ep_square = ep
        self.halfmove = halfmove
        self.fullmove = fullmove
        # Validate both kings exist
        if self._find_king("w") is None or self._find_king("b") is None:
            raise ValueError("FEN must contain both kings")
        key = self._rep_key()
        self.position_counts = {key: 1}

    def _board_fen(self) -> str:
        out_rows: list[str] = []
        for r in range(8):
            empty = 0
            row_s = ""
            for c in range(8):
                p = self.grid[r][c]
                if p is None:
                    empty += 1
                else:
                    if empty:
                        row_s += str(empty)
                        empty = 0
                    row_s += p
            if empty:
                row_s += str(empty)
            out_rows.append(row_s)
        return "/".join(out_rows)

    def _rep_key(self) -> str:
        return f"{self._board_fen()} {self.turn} {self.castling} {self.ep_square or '-'}"

    def fen(self) -> str:
        return f"{self._board_fen()} {self.turn} {self.castling or '-'} {self.ep_square or '-'} {self.halfmove} {self.fullmove}"

    def clone(self) -> ChessBoard:
        b = ChessBoard.__new__(ChessBoard)
        b.grid = [row[:] for row in self.grid]
        b.turn = self.turn
        b.castling = self.castling
        b.ep_square = self.ep_square
        b.halfmove = self.halfmove
        b.fullmove = self.fullmove
        b.position_counts = dict(self.position_counts)
        return b

    def _find_king(self, color: str) -> tuple[int, int] | None:
        target = "K" if color == "w" else "k"
        for r in range(8):
            for c in range(8):
                if self.grid[r][c] == target:
                    return r, c
        return None

    def is_square_attacked(self, row: int, col: int, by_color: str) -> bool:
        # Pawns
        pawn = "P" if by_color == "w" else "p"
        p_row = row + 1 if by_color == "w" else row - 1
        if 0 <= p_row < 8:
            for dc in (-1, 1):
                nc = col + dc
                if 0 <= nc < 8 and self.grid[p_row][nc] == pawn:
                    return True

        # Knights
        knight = "N" if by_color == "w" else "n"
        for dr, dc in ((-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1)):
            nr, nc = row + dr, col + dc
            if 0 <= nr < 8 and 0 <= nc < 8 and self.grid[nr][nc] == knight:
                return True

        # Kings
        king = "K" if by_color == "w" else "k"
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = row + dr, col + dc
                if 0 <= nr < 8 and 0 <= nc < 8 and self.grid[nr][nc] == king:
                    return True

        # Orthogonal sliders (R, Q)
        rook = "R" if by_color == "w" else "r"
        queen = "Q" if by_color == "w" else "q"
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nr, nc = row + dr, col + dc
            while 0 <= nr < 8 and 0 <= nc < 8:
                p = self.grid[nr][nc]
                if p is not None:
                    if p == rook or p == queen:
                        return True
                    break
                nr += dr
                nc += dc

        # Diagonal sliders (B, Q)
        bishop = "B" if by_color == "w" else "b"
        for dr, dc in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            nr, nc = row + dr, col + dc
            while 0 <= nr < 8 and 0 <= nc < 8:
                p = self.grid[nr][nc]
                if p is not None:
                    if p == bishop or p == queen:
                        return True
                    break
                nr += dr
                nc += dc

        return False

    def is_in_check(self, color: str | None = None) -> bool:
        c = color or self.turn
        kpos = self._find_king(c)
        if kpos is None:
            return False
        opp = "b" if c == "w" else "w"
        return self.is_square_attacked(kpos[0], kpos[1], opp)

    def _pseudo_legal_moves(self) -> list[LegalMove]:
        moves: list[LegalMove] = []
        color = self.turn
        opp = "b" if color == "w" else "w"

        for r in range(8):
            for c in range(8):
                p = self.grid[r][c]
                if p is None or piece_color(p) != color:
                    continue
                from_sq = rc_to_sq(r, c)
                kind = p.lower()

                if kind == "p":
                    direction = -1 if color == "w" else 1
                    start_row = 6 if color == "w" else 1
                    promo_row = 0 if color == "w" else 7
                    nr = r + direction
                    if 0 <= nr < 8 and self.grid[nr][c] is None:
                        if nr == promo_row:
                            for pr in ("q", "r", "b", "n"):
                                moves.append(
                                    LegalMove(f"{from_sq}{rc_to_sq(nr, c)}{pr}", from_sq, rc_to_sq(nr, c), p, None, pr)
                                )
                        else:
                            moves.append(LegalMove(f"{from_sq}{rc_to_sq(nr, c)}", from_sq, rc_to_sq(nr, c), p, None, None))
                            if r == start_row:
                                nr2 = r + 2 * direction
                                if self.grid[nr2][c] is None:
                                    moves.append(
                                        LegalMove(f"{from_sq}{rc_to_sq(nr2, c)}", from_sq, rc_to_sq(nr2, c), p, None, None)
                                    )
                    # Captures & en passant
                    for dc in (-1, 1):
                        nc = c + dc
                        if 0 <= nr < 8 and 0 <= nc < 8:
                            target = self.grid[nr][nc]
                            to_sq = rc_to_sq(nr, nc)
                            if target is not None and piece_color(target) == opp:
                                if nr == promo_row:
                                    for pr in ("q", "r", "b", "n"):
                                        moves.append(
                                            LegalMove(f"{from_sq}{to_sq}{pr}", from_sq, to_sq, p, target, pr)
                                        )
                                else:
                                    moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, target, None))
                            elif self.ep_square == to_sq:
                                ep_pawn = self.grid[r][nc]
                                if ep_pawn and ep_pawn.lower() == "p" and piece_color(ep_pawn) == opp:
                                    moves.append(
                                        LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, ep_pawn, None, is_en_passant=True)
                                    )

                elif kind == "n":
                    for dr, dc in ((-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1)):
                        nr, nc = r + dr, c + dc
                        if 0 <= nr < 8 and 0 <= nc < 8:
                            target = self.grid[nr][nc]
                            if target is None or piece_color(target) == opp:
                                to_sq = rc_to_sq(nr, nc)
                                moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, target, None))

                elif kind in ("b", "r", "q"):
                    dirs: list[tuple[int, int]] = []
                    if kind in ("b", "q"):
                        dirs.extend([(-1, -1), (-1, 1), (1, -1), (1, 1)])
                    if kind in ("r", "q"):
                        dirs.extend([(-1, 0), (1, 0), (0, -1), (0, 1)])
                    for dr, dc in dirs:
                        nr, nc = r + dr, c + dc
                        while 0 <= nr < 8 and 0 <= nc < 8:
                            target = self.grid[nr][nc]
                            to_sq = rc_to_sq(nr, nc)
                            if target is None:
                                moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, None, None))
                            else:
                                if piece_color(target) == opp:
                                    moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, target, None))
                                break
                            nr += dr
                            nc += dc

                elif kind == "k":
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            if dr == 0 and dc == 0:
                                continue
                            nr, nc = r + dr, c + dc
                            if 0 <= nr < 8 and 0 <= nc < 8:
                                target = self.grid[nr][nc]
                                if target is None or piece_color(target) == opp:
                                    to_sq = rc_to_sq(nr, nc)
                                    moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, target, None))

                    # Castling
                    home_row = 7 if color == "w" else 0
                    if r == home_row and c == 4 and not self.is_square_attacked(home_row, 4, opp):
                        k_right = "K" if color == "w" else "k"
                        q_right = "Q" if color == "w" else "q"
                        k_rook = "R" if color == "w" else "r"
                        if (
                            k_right in self.castling
                            and self.grid[home_row][5] is None
                            and self.grid[home_row][6] is None
                            and self.grid[home_row][7] == k_rook
                            and not self.is_square_attacked(home_row, 5, opp)
                            and not self.is_square_attacked(home_row, 6, opp)
                        ):
                            to_sq = rc_to_sq(home_row, 6)
                            moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, None, None, is_castling=True))
                        if (
                            q_right in self.castling
                            and self.grid[home_row][3] is None
                            and self.grid[home_row][2] is None
                            and self.grid[home_row][1] is None
                            and self.grid[home_row][0] == k_rook
                            and not self.is_square_attacked(home_row, 3, opp)
                            and not self.is_square_attacked(home_row, 2, opp)
                        ):
                            to_sq = rc_to_sq(home_row, 2)
                            moves.append(LegalMove(f"{from_sq}{to_sq}", from_sq, to_sq, p, None, None, is_castling=True))

        return moves

    def _apply_raw(self, mv: LegalMove) -> None:
        fr, fc = sq_to_rc(mv.from_sq)
        tr, tc = sq_to_rc(mv.to_sq)
        moving = self.grid[fr][fc]
        assert moving is not None
        color = piece_color(moving)
        kind = moving.lower()

        # En passant capture removes pawn on (fr, tc)
        if mv.is_en_passant:
            self.grid[fr][tc] = None

        self.grid[fr][fc] = None
        if mv.promotion:
            self.grid[tr][tc] = mv.promotion.upper() if color == "w" else mv.promotion.lower()
        else:
            self.grid[tr][tc] = moving

        # Castling rook movement
        if mv.is_castling:
            if tc == 6:
                self.grid[tr][5] = self.grid[tr][7]
                self.grid[tr][7] = None
            elif tc == 2:
                self.grid[tr][3] = self.grid[tr][0]
                self.grid[tr][0] = None

        # Update castling rights
        rights = set(self.castling if self.castling != "-" else "")
        if kind == "k":
            if color == "w":
                rights.discard("K")
                rights.discard("Q")
            else:
                rights.discard("k")
                rights.discard("q")
        if mv.from_sq == "h1" or mv.to_sq == "h1":
            rights.discard("K")
        if mv.from_sq == "a1" or mv.to_sq == "a1":
            rights.discard("Q")
        if mv.from_sq == "h8" or mv.to_sq == "h8":
            rights.discard("k")
        if mv.from_sq == "a8" or mv.to_sq == "a8":
            rights.discard("q")
        self.castling = "".join(c for c in "KQkq" if c in rights) or "-"

        # Update en passant square
        if kind == "p" and abs(tr - fr) == 2:
            ep_r = (fr + tr) // 2
            self.ep_square = rc_to_sq(ep_r, fc)
        else:
            self.ep_square = None

        # Halfmove & fullmove
        if kind == "p" or mv.captured is not None:
            self.halfmove = 0
        else:
            self.halfmove += 1
        if color == "b":
            self.fullmove += 1
        self.turn = "b" if color == "w" else "w"

    def legal_moves(self) -> list[LegalMove]:
        mover = self.turn
        out: list[LegalMove] = []
        for mv in self._pseudo_legal_moves():
            clone = self.clone()
            clone._apply_raw(mv)
            if not clone.is_in_check(mover):
                out.append(mv)
        return out

    def move_to_san(self, mv: LegalMove, all_legal: list[LegalMove] | None = None) -> str:
        legal = all_legal if all_legal is not None else self.legal_moves()
        if mv.is_castling:
            base = "O-O" if mv.to_sq[0] == "g" else "O-O-O"
        elif mv.piece.lower() == "p":
            if mv.captured is not None or mv.is_en_passant:
                base = f"{mv.from_sq[0]}x{mv.to_sq}"
            else:
                base = mv.to_sq
            if mv.promotion:
                base += f"={mv.promotion.upper()}"
        else:
            p_char = mv.piece.upper()
            same = [
                m for m in legal
                if m.to_sq == mv.to_sq and m.piece.upper() == p_char and m.from_sq != mv.from_sq
            ]
            disamb = ""
            if same:
                same_file = any(m.from_sq[0] == mv.from_sq[0] for m in same)
                same_rank = any(m.from_sq[1] == mv.from_sq[1] for m in same)
                if not same_file:
                    disamb = mv.from_sq[0]
                elif not same_rank:
                    disamb = mv.from_sq[1]
                else:
                    disamb = mv.from_sq
            cap = "x" if mv.captured is not None else ""
            base = f"{p_char}{disamb}{cap}{mv.to_sq}"

        clone = self.clone()
        clone._apply_raw(mv)
        if clone.is_in_check():
            if not clone.legal_moves():
                base += "#"
            else:
                base += "+"
        return base

    def push_uci(self, uci: str) -> tuple[LegalMove, str]:
        norm = uci.strip().lower()
        legal = self.legal_moves()
        match = next((m for m in legal if m.uci == norm), None)
        if match is None and len(norm) == 4:
            # Auto-promote to queen if promotion omitted
            match = next((m for m in legal if m.uci == f"{norm}q"), None)
        if match is None:
            raise ValueError(f"Illegal move: {uci}")
        san = self.move_to_san(match, legal)
        self._apply_raw(match)
        rep = self._rep_key()
        self.position_counts[rep] = self.position_counts.get(rep, 0) + 1
        return match, san

    def uci_to_san(self, uci: str) -> str | None:
        norm = uci.strip().lower()
        legal = self.legal_moves()
        match = next((m for m in legal if m.uci == norm), None)
        if match is None and len(norm) == 4:
            match = next((m for m in legal if m.uci == f"{norm}q"), None)
        if match is None:
            return None
        return self.move_to_san(match, legal)

    def is_insufficient_material(self) -> bool:
        pieces: list[tuple[str, int, int]] = []
        for r in range(8):
            for c in range(8):
                p = self.grid[r][c]
                if p and p.lower() != "k":
                    pieces.append((p, r, c))
        if not pieces:
            return True
        if len(pieces) == 1 and pieces[0][0].lower() in ("n", "b"):
            return True
        if len(pieces) == 2 and all(x[0].lower() == "b" for x in pieces):
            c1 = (pieces[0][1] + pieces[0][2]) % 2
            c2 = (pieces[1][1] + pieces[1][2]) % 2
            if c1 == c2:
                return True
        return False

    def is_checkmate(self) -> bool:
        return self.is_in_check() and len(self.legal_moves()) == 0

    def is_stalemate(self) -> bool:
        return (not self.is_in_check()) and len(self.legal_moves()) == 0

    def is_threefold_repetition(self) -> bool:
        return any(cnt >= 3 for cnt in self.position_counts.values())

    def is_draw(self) -> bool:
        return (
            self.is_stalemate()
            or self.halfmove >= 100
            or self.is_insufficient_material()
            or self.is_threefold_repetition()
        )

    def current_turn_name(self) -> str:
        return "white" if self.turn == "w" else "black"

    def material_eval_cp(self) -> int:
        score = 0
        for r in range(8):
            for c in range(8):
                p = self.grid[r][c]
                if not p:
                    continue
                val = PIECE_VALUES.get(p.lower(), 0)
                if val >= 20000:
                    continue
                center_bonus = 12 if (2 <= r <= 5 and 2 <= c <= 5) else 0
                if p.isupper():
                    score += val + center_bonus
                else:
                    score -= val + center_bonus
        return score

    def count_non_king_pieces(self) -> int:
        total = 0
        for r in range(8):
            for c in range(8):
                p = self.grid[r][c]
                if p and p.lower() != "k":
                    total += 1
        return total

    def has_hanging_piece(self, color: str) -> bool:
        opp = "b" if color == "w" else "w"
        for r in range(8):
            for c in range(8):
                p = self.grid[r][c]
                if not p or piece_color(p) != color or p.lower() in ("k", "p"):
                    continue
                attacked = self.is_square_attacked(r, c, opp)
                defended = self.is_square_attacked(r, c, color)
                if attacked and not defended:
                    return True
        return False
