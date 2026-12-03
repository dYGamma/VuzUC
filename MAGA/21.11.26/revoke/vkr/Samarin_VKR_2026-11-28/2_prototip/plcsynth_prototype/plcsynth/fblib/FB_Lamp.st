FUNCTION_BLOCK FB_Lamp
(* Signal lamp on a discrete output: steady light or flashing. *)
VAR_INPUT
  Cmd : BOOL;                   (* TRUE = lamp on *)
  Flash : BOOL;                 (* TRUE = flashing instead of steady light *)
  HalfPeriod : TIME := T#500ms; (* flashing: duration of the on and off phases *)
END_VAR
VAR_OUTPUT
  Q : BOOL;
END_VAR
VAR
  tBlink : TON;
  phase : BOOL;
END_VAR
  tBlink(IN := Cmd AND Flash, PT := HalfPeriod);
  IF NOT (Cmd AND Flash) THEN
    phase := TRUE;
  ELSIF tBlink.Q THEN
    phase := NOT phase;
    tBlink(IN := FALSE);          (* restart the next phase *)
  END_IF;
  Q := Cmd AND (phase OR NOT Flash);
END_FUNCTION_BLOCK
