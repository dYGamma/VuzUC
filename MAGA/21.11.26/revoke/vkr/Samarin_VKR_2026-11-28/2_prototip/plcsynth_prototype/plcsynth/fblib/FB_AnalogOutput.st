FUNCTION_BLOCK FB_AnalogOutput
(* Analog output: engineering value -> raw value of the output channel. *)
VAR_INPUT
  Setpoint : REAL;
  EngLo : REAL := 0.0;
  EngHi : REAL := 100.0;
  RawLo : INT := 0;
  RawHi : INT := 27648;
END_VAR
VAR_OUTPUT
  Raw : INT;
END_VAR
VAR
  x : REAL;
END_VAR
  IF EngHi > EngLo THEN
    x := LIMIT(EngLo, Setpoint, EngHi);
    Raw := REAL_TO_INT(INT_TO_REAL(RawLo) + (x - EngLo) / (EngHi - EngLo) * (INT_TO_REAL(RawHi) - INT_TO_REAL(RawLo)));
  ELSE
    Raw := RawLo;
  END_IF;
END_FUNCTION_BLOCK
