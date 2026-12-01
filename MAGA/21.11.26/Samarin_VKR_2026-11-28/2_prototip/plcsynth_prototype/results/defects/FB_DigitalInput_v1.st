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
  tOn : TON;
  tOff : TON;
END_VAR
  x := RawIn XOR Invert;
  tOn(IN := x, PT := FilterTime);
  tOff(IN := NOT x, PT := FilterTime);
  IF tOn.Q THEN
    Q := TRUE;
  ELSIF tOff.Q THEN
    Q := FALSE;
  END_IF;
END_FUNCTION_BLOCK
