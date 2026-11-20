import json
import argparse
import sys

dct_success = {}
dct_failed = {}
all_models = set()

parser = argparse.ArgumentParser(description="Reading JSONL file")
parser.add_argument("filepath", help="Path to the file")  # Обязательный аргумент
args = parser.parse_args()


def add_success_model(record, model_name):
    if model_name not in dct_success:
        dct_success[model_name] = {"attempts": 0, "seconds": 0}
    dct_success[model_name]['attempts'] += 1
    dct_success[model_name]['seconds'] += record["seconds"]


def add_failed_model(record, model_name):
    if model_name not in dct_failed:
        dct_failed[model_name] = {}
    error_type = record['status']
    dct_failed[model_name][error_type] = (dct_failed[model_name].get(error_type, 0) + 1)


def route_given_model(record):
    model_name = record["model"]
    if record['ok']:
        add_success_model(record, model_name)
    else:
        add_failed_model(record, model_name)
    all_models.add(model_name)


def validate_line(line, line_number):
    if line.strip():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            print(f"Incorrect line #{line_number}")
            sys.exit(1)
        return record
    return False


def read_data():
    with open(args.filepath, "r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            record = validate_line(line, line_number)
            if record:
                route_given_model(record)


def show_model_fail_and_success(model_name):
    success, avg = format_model_success(model_name)
    failed_count = 0

    for error_type, counts in dct_failed[model_name].items():
        failed_count += counts
    checks = success + failed_count
    percent = success / checks * 100

    return (
        f"{model_name:<20} {checks:>10} {success:>10} {failed_count:>10} {percent:>10.2f}"
        f" {avg:>10.2f}"
    )


def show_model_failed(model_name):

    failed_count = 0
    for error_type, counts in dct_failed[model_name].items():
        failed_count += counts
    return (
        f"{model_name:<20} {failed_count:>10} {0:>10} {failed_count:>10} {0.00:>10.2f}"
        f" {'-  ':>10}"
    )


def show_model_success(model_name):
    success, avg = format_model_success(model_name)
    failed_count = 0
    checks = success
    percent = 100

    return (
        f"{model_name:<20} {checks:>10} {success:>10} {failed_count:>10} {percent:>10.2f}"
        f" {avg:>10.2f}"
    )


def format_model_success(model_name):
    success = dct_success[model_name]['attempts']
    avg = dct_success[model_name]['seconds'] / success
    return success, avg


def show_failed_errors():
    failed_list = []
    for model_failed in dct_failed:
        failed_list.append(f'{model_failed}\n')
        for error_type, counts in dct_failed[model_failed].items():
            failed_list.append(f' {error_type}:{counts}\n')
    return failed_list
def show_result():
    print(f"{'Model':<20} {'Checks':>10} {'Success times':>10}, {'Fail times':>10}, {'Success%':>10}, {'Avg, sec':>10}")

    for model_name in all_models:
        if model_name in dct_failed and model_name in dct_success:
            print(show_model_fail_and_success(model_name))
        elif model_name in dct_failed:
            print(show_model_failed(model_name))
        elif model_name in dct_success:
            print(show_model_success(model_name))

    error_types = show_failed_errors()
    print("".join(error_types))


def main():
    read_data()
    show_result()


main()