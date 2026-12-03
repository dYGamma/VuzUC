FUNCTION_BLOCK FB_DigitalInput
(* Discrete input with inversion (normally closed contacts) and debounce filter. *)
VAR_INPUT
  RawIn : BOOL;
  Invert : BOOL := FALSE;       (* TRUE for normally closed contacts *)
  FilterTime : TIME := T#20ms;
END_VAR
VAR_OUTPUT
  Q : BOOL;
END_VAR
VAR
  x : BOOL;
  tmrOn : TON;
  tmrOff : TON;
END_VAR
  x := RawIn XOR Invert;
  tmrOn(IN := x, PT := FilterTime);
  tmrOff(IN := NOT x, PT := FilterTime);
  IF tmrOn.Q THEN
    Q := TRUE;
  ELSIF tmrOff.Q THEN
    Q := FALSE;
  END_IF;
END_FUNCTION_BLOCK
