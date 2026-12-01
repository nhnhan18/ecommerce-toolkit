                result_df = verify_prices(final_df, reference_dt, environment)

                mapped = int((final_df["Mapping Status"] == "Mapped").sum())
                retrieval_errors = int((final_df["Retrieval Error"] != "").sum())
                passed = int((result_df["Verification Status"] == STATUS_PASS).sum())
                failed = int((result_df["Verification Status"] == STATUS_FAIL).sum())
                errors = int((result_df["Verification Status"] == STATUS_ERROR).sum())
                not_effective = int(
                    (result_df["Verification Status"] == STATUS_NOT_EFFECTIVE).sum()
                )

                st.session_state["process_mode"] = "Full Verification"
                st.session_state["verification_result"] = result_df
                st.session_state["final_df"] = final_df
                st.session_state["summary"] = {
                    "Total SKU": len(result_df),
                    "Successfully Mapped": mapped,
                    "Price Mismatch": failed,
                    "Retrieval Errors": retrieval_errors,
                    "PASS": passed,
                    "ERROR": errors,
                    "NOT EFFECTIVE": not_effective
                }
                st.session_state["duplicate_articles"] = list(duplicate_articles)
                st.session_state["environment"] = environment
                st.session_state["brand_label"] = brand_label
                status_text.success(f"{environment} price verification completed!")

            st.session_state["export_result"] = result_df
            st.session_state["export_environment"] = environment
            st.session_state["export_brand"] = brand
            st.rerun()

        except Exception as exc:
            st.error(f"Process failed: {str(exc)}")


# ==========================================
# 06. DISPLAY RESULTS
# ==========================================

if "process_mode" in st.session_state:
    mode = st.session_state["process_mode"]
    result_environment = st.session_state.get("environment", "Staging")
    result_brand = st.session_state.get("brand_label", "Selected Brand")
    st.divider()

    if mode == "Scrape Only":
        result_df = st.session_state["scrape_result"]
        st.header(f"{result_brand} · {result_environment} Price Results")

        total_sku = len(result_df)
        successful = int((result_df["Retrieval Error"] == "").sum())
        retrieval_errors = total_sku - successful
        col1, col2, col3 = st.columns(3)
        col1.metric("Total SKU", total_sku)
        col2.metric("Successfully Retrieved", successful)
        col3.metric("Retrieval Errors", retrieval_errors)

        st.subheader("Scraped Prices")
        copy_all_button(result_df, "copy-scraped-prices")
        st.dataframe(result_df, use_container_width=True, hide_index=True)

        error_df = result_df[result_df["Retrieval Error"] != ""]
        if not error_df.empty:
            st.subheader("Retrieval Errors")
            st.dataframe(
                error_df[["SKU", "Retrieval Error"]],
                use_container_width=True,
                hide_index=True,
            )

    elif mode == "Full Verification":
        result_df = st.session_state["verification_result"]
        final_df = st.session_state["final_df"]
        summary = st.session_state["summary"]
        st.header(f"{result_brand} · {result_environment} Verification Dashboard")
        if "Reference Date" in result_df.columns and not result_df.empty:
            st.caption(f"Reference date: {result_df['Reference Date'].iloc[0]}")

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Total SKU", summary["Total SKU"])
        col2.metric(
            "Successfully Mapped",
            f'{summary["Successfully Mapped"]}/{summary["Total SKU"]}',
        )
        col3.metric("Price Mismatch", summary["Price Mismatch"])
        col4.metric("Retrieval Errors", summary["Retrieval Errors"])

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("PASS", summary["PASS"])
        col2.metric("FAIL", summary["Price Mismatch"])
        col3.metric("ERROR", summary["ERROR"])
        col4.metric("NOT EFFECTIVE", summary.get("NOT EFFECTIVE", 0))

        st.subheader("Verification Results")
        copy_all_button(result_df, "copy-verification-results")
        st.dataframe(result_df, use_container_width=True, hide_index=True)

        mismatch_df = result_df[result_df["Verification Status"] == STATUS_FAIL]
        if not mismatch_df.empty:
            st.subheader("Price Mismatch")
            st.dataframe(mismatch_df, use_container_width=True, hide_index=True)

        error_df = final_df[final_df["Retrieval Error"] != ""]
        if not error_df.empty:
            st.subheader("Retrieval Errors")
            st.dataframe(
                error_df[["SKU", "Retrieval Error"]],
                use_container_width=True,
                hide_index=True,
            )

        mapping_error_df = final_df[final_df["Mapping Status"] != "Mapped"]
        if not mapping_error_df.empty:
            st.subheader("SKU Mapping Errors")
            st.dataframe(
                mapping_error_df[["SKU", "Style Code"]],
                use_container_width=True,
                hide_index=True,
            )

        duplicate_articles = st.session_state.get("duplicate_articles", [])
        if duplicate_articles:
            st.warning("Duplicate Articles found: " + ", ".join(duplicate_articles))


# ==========================================
# 07. EXCEL EXPORT
# ==========================================

if "export_result" in st.session_state:
    st.divider()
    st.subheader("Export Results")
    output = io.BytesIO()

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        st.session_state["export_result"].to_excel(
            writer,
            sheet_name="SKU Details",
            index=False
        )

    export_environment = st.session_state.get("export_environment", "Staging")
    export_brand = st.session_state.get("export_brand", "CK")
    env_prefix = "Stag" if export_environment == "Staging" else "Prod"
    file_name = (
        f"Pricing_{export_brand}_{env_prefix}_"
        f"{datetime.now().strftime('%d%m%y')}.xlsx"
    )

    st.download_button(
        label="⬇️ Download Excel",
        data=output.getvalue(),
        file_name=file_name,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True
    )
