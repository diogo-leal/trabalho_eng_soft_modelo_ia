import pandas as pd
import numpy as np
import warnings
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import os
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score
import mlflow
import mlflow.sklearn

warnings.filterwarnings('ignore', category=UserWarning)

def main():
    print("=" * 70)
    print("      PROJEÇÃO DE CRESCIMENTO DO BANCO DE DADOS (POSTGRES)")
    print("=" * 70)

    # Configuração do MLflow
    mlflow.set_experiment("Projecao_Tamanho_Banco_Postgres")

    # 1. Carga dos dados
    csv_file = "historico_tamanho_tabelas.csv"
    if not os.path.exists(csv_file):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        csv_file = os.path.join(script_dir, "historico_tamanho_tabelas.csv")
        
    df = pd.read_csv(csv_file, sep=';')
    
    # Tratamento de datas e ordenação
    df['historico_dt_coleta'] = pd.to_datetime(df['historico_dt_coleta'])
    df = df.sort_values('historico_dt_coleta').reset_index(drop=True)
    
    # Conversão de MB para GB
    df['tamanho_gb'] = df['tamanho_total_mb'] / 1024.0

    min_date = df['historico_dt_coleta'].min()
    max_date = df['historico_dt_coleta'].max()
    tamanho_atual_gb = df['tamanho_gb'].iloc[-1]
    
    print(f"\n[INFO] Série Histórica: de {min_date.strftime('%d/%m/%Y')} até {max_date.strftime('%d/%m/%Y')} ({len(df)} registros)")
    print(f"[INFO] Tamanho Atual ({max_date.strftime('%d/%m/%Y')}): {tamanho_atual_gb:.2f} GB ({tamanho_atual_gb/1024:.2f} TB)")

    # 2. Engenharia de Features de Tempo
    df['days'] = (df['historico_dt_coleta'] - min_date).dt.days

    # Recurso para Regressão Linear Segmentada (Piecewise)
    break_date = pd.to_datetime('2020-01-01')
    break_days = (break_date - min_date).days
    df['days_after_2020'] = np.maximum(0, df['days'] - break_days)

    # Mapeamento de alvos futuros para logging e projeções
    anos_futuros = [1, 2, 3, 5]
    future_targets = {}
    for anos in anos_futuros:
        target_date = max_date + pd.DateOffset(years=anos)
        target_days = (target_date - min_date).days
        target_days_2020 = max(0, target_days - break_days)
        future_targets[anos] = {
            'date': target_date,
            'days': target_days,
            'days_2020': target_days_2020
        }

    # Iniciando Run Principal no MLflow para consolidação da execução
    with mlflow.start_run(run_name="Comparativo_Modelos_Projecao") as parent_run:
        mlflow.log_param("dataset_min_date", min_date.strftime('%Y-%m-%d'))
        mlflow.log_param("dataset_max_date", max_date.strftime('%Y-%m-%d'))
        mlflow.log_param("dataset_total_registros", len(df))
        mlflow.log_metric("tamanho_atual_gb", tamanho_atual_gb)

        # ---------------------------------------------------------
        # MODELO 1: Regressão Linear Simples (2009-2026 completo)
        # ---------------------------------------------------------
        lr_full = LinearRegression()
        lr_full.fit(df[['days']], df['tamanho_gb'])
        df['pred_full'] = lr_full.predict(df[['days']])

        r2_full = r2_score(df['tamanho_gb'], df['pred_full'])
        mae_full = mean_absolute_error(df['tamanho_gb'], df['pred_full'])

        with mlflow.start_run(run_name="1_Linear_Simples", nested=True):
            mlflow.log_param("modelo_tipo", "LinearRegression_Simples")
            mlflow.log_param("periodo_treino", "Completo (2009-2026)")
            mlflow.log_metric("r2", r2_full)
            mlflow.log_metric("mae_gb", mae_full)

            for anos, t_info in future_targets.items():
                pred = lr_full.predict(pd.DataFrame([[t_info['days']]], columns=['days']))[0]
                mlflow.log_metric(f"pred_{anos}anos_gb", pred)
            
            mlflow.sklearn.log_model(lr_full, "model_linear_simples")

        # ---------------------------------------------------------
        # MODELO 2: Regressão Linear Pós-2020 (Apenas dados recentes)
        # ---------------------------------------------------------
        df_2020 = df[df['historico_dt_coleta'] >= break_date].copy()
        lr_2020 = LinearRegression()
        lr_2020.fit(df_2020[['days']], df_2020['tamanho_gb'])
        df_2020['pred_2020'] = lr_2020.predict(df_2020[['days']])

        r2_2020 = r2_score(df_2020['tamanho_gb'], df_2020['pred_2020'])
        mae_2020 = mean_absolute_error(df_2020['tamanho_gb'], df_2020['pred_2020'])

        with mlflow.start_run(run_name="2_Linear_Pos_2020", nested=True):
            mlflow.log_param("modelo_tipo", "LinearRegression_Pos2020")
            mlflow.log_param("periodo_treino", "Filtrado (>= 2020-01-01)")
            mlflow.log_param("break_date", "2020-01-01")
            mlflow.log_metric("r2", r2_2020)
            mlflow.log_metric("mae_gb", mae_2020)

            for anos, t_info in future_targets.items():
                pred = lr_2020.predict(pd.DataFrame([[t_info['days']]], columns=['days']))[0]
                mlflow.log_metric(f"pred_{anos}anos_gb", pred)

            mlflow.sklearn.log_model(lr_2020, "model_linear_2020")

        # ---------------------------------------------------------
        # MODELO 3: Regressão Linear Segmentada / Piecewise (RECOMENDADO)
        # ---------------------------------------------------------
        lr_pw = LinearRegression()
        lr_pw.fit(df[['days', 'days_after_2020']], df['tamanho_gb'])
        df['pred_pw'] = lr_pw.predict(df[['days', 'days_after_2020']])

        r2_pw = r2_score(df['tamanho_gb'], df['pred_pw'])
        mae_pw = mean_absolute_error(df['tamanho_gb'], df['pred_pw'])

        coef_diario = lr_pw.coef_[0] + lr_pw.coef_[1]
        coef_anual = coef_diario * 365.25

        with mlflow.start_run(run_name="3_Piecewise_Segmentada", nested=True):
            mlflow.log_param("modelo_tipo", "Piecewise_LinearRegression")
            mlflow.log_param("break_date", "2020-01-01")
            mlflow.log_param("recomendado", True)
            mlflow.log_metric("r2", r2_pw)
            mlflow.log_metric("mae_gb", mae_pw)
            mlflow.log_metric("taxa_crescimento_mb_dia", coef_diario * 1024.0)
            mlflow.log_metric("taxa_crescimento_gb_ano", coef_anual)

            for anos, t_info in future_targets.items():
                pred = lr_pw.predict(pd.DataFrame([[t_info['days'], t_info['days_2020']]], columns=['days', 'days_after_2020']))[0]
                mlflow.log_metric(f"pred_{anos}anos_gb", pred)

            mlflow.sklearn.log_model(lr_pw, "model_piecewise")

        # Métricas consolidadas no Parent Run
        mlflow.log_metric("best_r2_piecewise", r2_pw)
        mlflow.log_metric("best_mae_piecewise", mae_pw)

        # ---------------------------------------------------------
        # Avaliação de Desempenho dos Modelos (Console)
        # ---------------------------------------------------------
        print("\n" + "=" * 70)
        print("               AVALIAÇÃO E MÉTRICAS DOS MODELOS")
        print("=" * 70)
        print(f"1. Linear Simples (Histórico Completo 2009-2026): R² = {r2_full:.4f} | MAE = {mae_full:.2f} GB")
        print(f"2. Linear Filtrada (Treinada Apenas Pós-2020):   R² = {r2_2020:.4f} | MAE = {mae_2020:.2f} GB")
        print(f"3. Linear Segmentada (Piecewise com Quebra 2020): R² = {r2_pw:.4f} | MAE = {mae_pw:.2f} GB [RECOMENDADO]")

        # ---------------------------------------------------------
        # Projeção Futura
        # ---------------------------------------------------------
        print("\n" + "=" * 70)
        print("                   PROJEÇÕES DE CRESCIMENTO")
        print("=" * 70)
        print(f"{'Data Alvo':<12} | {'Anos':<5} | {'Linear Simples':<16} | {'Linear Pós-2020':<16} | {'Piecewise (Recomendado)':<22}")
        print("-" * 78)

        for anos, t_info in future_targets.items():
            pred_full = lr_full.predict(pd.DataFrame([[t_info['days']]], columns=['days']))[0]
            pred_2020 = lr_2020.predict(pd.DataFrame([[t_info['days']]], columns=['days']))[0]
            pred_pw = lr_pw.predict(pd.DataFrame([[t_info['days'], t_info['days_2020']]], columns=['days', 'days_after_2020']))[0]

            print(f"{t_info['date'].strftime('%d/%m/%Y'):<12} | +{anos:<4} | {pred_full:7.2f} GB ({pred_full/1024:.2f}TB) | {pred_2020:7.2f} GB ({pred_2020/1024:.2f}TB) | {pred_pw:7.2f} GB ({pred_pw/1024:.2f}TB)")

        print("=" * 70)
        print(f"\n[INSIGHT] Taxa atual de crescimento estimada (Pós-2020): ~{coef_diario*1024:.2f} MB/dia ({coef_anual:.2f} GB/ano)")

        # ---------------------------------------------------------
        # Exportar CSV com a Projeção Diária dos próximos 5 anos
        # ---------------------------------------------------------
        print("\n[INFO] Gerando arquivo CSV com a projeção diária dos próximos 5 anos...")
        end_date_5y = max_date + pd.DateOffset(years=5)
        future_daily_dates = pd.date_range(start=max_date + pd.Timedelta(days=1), end=end_date_5y, freq='D')
        
        df_projecao = pd.DataFrame({'dt_coleta_projecao': future_daily_dates})
        df_projecao['days'] = (df_projecao['dt_coleta_projecao'] - min_date).dt.days
        df_projecao['days_after_2020'] = np.maximum(0, df_projecao['days'] - break_days)
        
        df_projecao['tamanho_estimado_gb'] = lr_pw.predict(df_projecao[['days', 'days_after_2020']])
        df_projecao['tamanho_estimado_mb'] = df_projecao['tamanho_estimado_gb'] * 1024.0
        df_projecao['tamanho_estimado_tb'] = df_projecao['tamanho_estimado_gb'] / 1024.0
        df_projecao['dt_coleta_projecao_str'] = df_projecao['dt_coleta_projecao'].dt.strftime('%Y-%m-%d')
        
        output_csv = "projecao_tamanho_banco_5_anos.csv"
        if not os.path.isabs(output_csv):
            script_dir = os.path.dirname(os.path.abspath(__file__))
            output_csv = os.path.join(script_dir, "projecao_tamanho_banco_5_anos.csv")

        df_projecao[['dt_coleta_projecao_str', 'tamanho_estimado_mb', 'tamanho_estimado_gb', 'tamanho_estimado_tb']].rename(
            columns={'dt_coleta_projecao_str': 'dt_coleta_projecao'}
        ).to_csv(output_csv, sep=';', index=False, float_format='%.4f')
        print(f"[SUCESSO] Projeção salva com sucesso em: '{output_csv}' ({len(df_projecao)} linhas diárias)")

        # ---------------------------------------------------------
        # 3. Geração do Gráfico Comparativo dos 3 Modelos
        # ---------------------------------------------------------
        print("\n[INFO] Gerando gráfico comparativo dos 3 modelos...")
        
        all_dates = pd.date_range(start=min_date, end=end_date_5y, freq='W')
        df_plot = pd.DataFrame({'date': all_dates})
        df_plot['days'] = (df_plot['date'] - min_date).dt.days
        df_plot['days_after_2020'] = np.maximum(0, df_plot['days'] - break_days)
        
        df_plot['pred_full'] = lr_full.predict(df_plot[['days']])
        df_plot['pred_2020'] = lr_2020.predict(df_plot[['days']])
        df_plot['pred_pw'] = lr_pw.predict(df_plot[['days', 'days_after_2020']])
        
        plt.figure(figsize=(14, 7), dpi=300)
        plt.style.use('seaborn-v0_8-whitegrid' if 'seaborn-v0_8-whitegrid' in plt.style.available else 'default')
        
        plt.scatter(df['historico_dt_coleta'], df['tamanho_gb'], color='#1f77b4', s=10, alpha=0.5, label='Histórico Real (2009-2026)')
        plt.plot(df_plot['date'], df_plot['pred_full'], color='#d62728', linestyle='--', linewidth=2, label=f'1. Linear Simples (R²={r2_full:.2f})')
        plt.plot(df_plot[df_plot['date'] >= break_date]['date'], df_plot[df_plot['date'] >= break_date]['pred_2020'], color='#ff7f0e', linestyle='-.', linewidth=2, label=f'2. Linear Pós-2020 (R²={r2_2020:.2f})')
        plt.plot(df_plot['date'], df_plot['pred_pw'], color='#2ca02c', linestyle='-', linewidth=2.5, label=f'3. Piecewise / Segmentada (R²={r2_pw:.2f}) [RECOMENDADO]')
        
        plt.axvline(x=max_date, color='black', linestyle=':', linewidth=1.5, label=f'Hoje ({max_date.strftime("%d/%m/%Y")})')
        plt.axvline(x=break_date, color='purple', linestyle=':', linewidth=1, label='Inflexão (2020)')

        plt.title('Comparação de Modelos de Regressão - Projeção do Tamanho do Banco de Dados (Postgres)', fontsize=14, fontweight='bold', pad=15)
        plt.xlabel('Data / Ano', fontsize=12, labelpad=10)
        plt.ylabel('Tamanho Total (GB)', fontsize=12, labelpad=10)
        
        plt.gca().xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
        plt.gca().xaxis.set_major_locator(mdates.YearLocator(2))
        plt.xlim(min_date - pd.DateOffset(years=1), end_date_5y + pd.DateOffset(months=6))
        plt.ylim(0, max(df_plot['pred_pw'].max(), df_plot['pred_2020'].max()) * 1.05)
        
        plt.legend(loc='upper left', frameon=True, facecolor='white', framealpha=0.9, fontsize=10)
        plt.grid(True, linestyle='--', alpha=0.6)
        
        output_png = "grafico_comparacao_modelos.png"
        if not os.path.isabs(output_png):
            script_dir = os.path.dirname(os.path.abspath(__file__))
            output_png = os.path.join(script_dir, "grafico_comparacao_modelos.png")

        plt.tight_layout()
        plt.savefig(output_png, dpi=300)
        plt.close()
        
        print(f"[SUCESSO] Gráfico comparativo salvo com sucesso em: '{output_png}'")

        # Registrar Artefatos no MLflow Parent Run
        mlflow.log_artifact(output_csv)
        mlflow.log_artifact(output_png)
        print("[SUCESSO] Experimento e artefatos registrados no MLflow com sucesso!")

if __name__ == "__main__":
    main()