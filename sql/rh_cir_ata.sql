SELECT distinct compare_date,
	parameter,
	t1.marker,
	platform,
	partner,
	run_id,
	base_version,
	compare_version,
	comparison_type,
	current_penetration,
	base_affected_count,
	compare_affected_count,
	base_total_device_count,
	compare_total_device_count,
	base_metrics,
	compare_metrics,
	difference,
	CASE
		WHEN difference < 5 THEN 'Go'
		WHEN difference > 5 THEN 'No Go'
	END AS decision
FROM (
		SELECT compare_date,
			parameter,
			marker,
			platform,
			partner,
			run_id,
			base_version,
			compare_version,
			comparison_type,
			current_penetration,
			base_affected_count,
			compare_affected_count,
			base_total_device_count,
			compare_total_device_count,
			base_metrics,
			compare_metrics,
			difference
		FROM rh2_dev.pre_aggr_cir
		WHERE platform = 'rdkb'
			AND compare_date = '{date}'
	) AS t1;

    -- LINK: https://us-east-1.console.aws.amazon.com/lambda/home?region=us-east-1#/functions/RH_Query_Trigger_Test?tab=code