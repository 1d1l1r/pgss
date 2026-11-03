-- Confirmed/inferred equipment registry from Luxium certificates and field settings.
INSERT INTO detector_system (
    code, scintillator_material, crystal_model, crystal_dimensions, crystal_serial,
    pmt_model, pmt_serial, digitizer_model, digitizer_serial,
    identification_status, identification_note
) VALUES
('ORTEC-10', 'LaBr3(Ce,Sr)', 'Luxium 38S38/2/B390S', '1.5 x 1.5 in', 'A24650', 'R6231-100-01', 'XL4695', 'MFG-DIGIBASE', '23102855', 'inferred_confirmed', 'Historical inventory also listed 23102852; settings, HV and serial sequence support 23102855.'),
('ORTEC-11', 'LaBr3(Ce,Sr)', 'Luxium 38S38/2/B390S', '1.5 x 1.5 in', 'A24651', 'R6231-100-01', 'XL4671', 'MFG-DIGIBASE', '23102856', 'physically_verified', NULL),
('ORTEC-12', 'LaBr3(Ce,Sr)', 'Luxium 38S38/2/B390S', '1.5 x 1.5 in', 'A24652', 'R6231-100-01', 'XL4689', 'MFG-DIGIBASE', '23102857', 'physically_verified', NULL),
('ORTEC-13', 'LaBr3(Ce,Sr)', 'Luxium 38S38/2/B390S', '1.5 x 1.5 in', 'A24653', 'R6231-100-01', 'XL4692', 'MFG-DIGIBASE', '23102858', 'inferred_confirmed', 'Pairing supported by settings, HV and serial sequence.');

INSERT INTO detector_configuration (
    detector_id, valid_from, gain, shaping_time_us, conversion_gain,
    lower_level_discriminator, upper_level_discriminator, high_voltage_v,
    factory_resolution_percent_662kev, source_note
)
SELECT id, TIMESTAMPTZ '2023-06-28 00:00:00+00',
       CASE code WHEN 'ORTEC-10' THEN 0.5480 WHEN 'ORTEC-11' THEN 0.5200 WHEN 'ORTEC-12' THEN 0.4100 WHEN 'ORTEC-13' THEN 0.4380 END,
       0.75, 1024, 10, 1023,
       CASE code WHEN 'ORTEC-10' THEN 642 WHEN 'ORTEC-11' THEN 571 WHEN 'ORTEC-12' THEN 633 WHEN 'ORTEC-13' THEN 641 END,
       CASE code WHEN 'ORTEC-10' THEN 2.06 WHEN 'ORTEC-11' THEN 2.09 WHEN 'ORTEC-12' THEN 2.13 WHEN 'ORTEC-13' THEN 2.15 END,
       'Luxium Cs-137 certificate and field settings supplied in 2026-10 discussion'
FROM detector_system
WHERE code IN ('ORTEC-10', 'ORTEC-11', 'ORTEC-12', 'ORTEC-13');
