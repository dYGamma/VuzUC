FUNCTION_BLOCK FB_AnalogInput
(* 4-20 mA analog input: scaling to engineering units and line monitoring (NAMUR NE 43).
   Status: 0 = OK, 1 = below 3.6 mA (wire break), 2 = above 21 mA.
   While the line is faulty Value keeps the last valid value. *)
VAR_INPUT
  Raw : INT;
  RawLo : INT := 0;             (* raw value at 4 mA *)
  RawHi : INT := 27648;         (* raw value at 20 mA *)
  EngLo : REAL := 0.0;          (* engineering value at 4 mA *)
  EngHi : REAL := 100.0;        (* engineering value at 20 mA *)
  RawFaultLo : INT := -691;     (* raw value at 3.6 mA *)
  RawFaultHi : INT := 29376;    (* raw value at 21 mA *)
END_VAR
VAR_OUTPUT
  Value : REAL;
  Fault : BOOL;
  Status : INT;
END_VAR
  IF Raw < RawFaultLo THEN
    Status := 1;
  ELSIF Raw > RawFaultHi THEN
    Status := 2;
  ELSE
    Status := 0;
  END_IF;
  Fault := Status <> 0;
  IF NOT Fault AND (RawHi <> RawLo) THEN
    Value := EngLo + (INT_TO_REAL(Raw) - INT_TO_REAL(RawLo)) * (EngHi - EngLo) / (INT_TO_REAL(RawHi) - INT_TO_REAL(RawLo));
  END_IF;
END_FUNCTION_BLOCK
